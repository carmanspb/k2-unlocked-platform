"""Bounded lifecycle checks using real host BusyBox and disposable daemons."""
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
DAEMON = r'''
#define _POSIX_C_SOURCE 200809L
#include <signal.h>
#include <stdlib.h>
#include <time.h>
static volatile sig_atomic_t done;
static void stop(int sig) { (void)sig; done = 1; }
int main(void) {
    if (getenv("K2_FIXTURE_EXIT")) return 1;
    signal(SIGTERM, getenv("K2_FIXTURE_IGNORE_TERM") ? SIG_IGN : stop);
    while (!done) { struct timespec pause = {0, 10000000}; nanosleep(&pause, 0); }
    return 0;
}
'''


class PlatformServices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.busybox = shutil.which('busybox')
        if not cls.busybox:
            raise unittest.SkipTest('Install host BusyBox to run lifecycle integration tests')
        cls.compiler = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.compiler.cleanup)
        folder = Path(cls.compiler.name)
        (folder / 'daemon.c').write_text(DAEMON)
        cls.daemon = folder / 'daemon'
        subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                        str(folder / 'daemon.c'), '-o', str(cls.daemon)], check=True)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.folder = self.base / 'run/k2-platform/services'
        self.folder.mkdir(parents=True, mode=0o700)
        profile = self.base / 'etc/k2-platform/image-profile'
        profile.parent.mkdir(parents=True)
        profile.write_text('system\n')
        deny = self.base / 'deny-ssh'
        deny.write_text('#!/bin/sh\nexit 1\n')
        deny.chmod(0o755)
        source = (ROOT / 'services/platform/k2-service').read_text()
        # Relocate a test copy; production has no test-root or UID override.
        source = source.replace('/bin/busybox', self.busybox)
        source = source.replace('/etc/k2-platform', str(self.base / 'etc/k2-platform'))
        source = source.replace('/run/k2-platform', str(self.base / 'run/k2-platform'))
        source = source.replace('/run/log', str(self.base / 'run/log'))
        source = source.replace('/sbin/syslogd', str(self.daemon)).replace('/usr/sbin/dropbear', str(self.daemon))
        source = source.replace('/usr/libexec/k2-platform/ssh-prepare', str(deny))
        source = source.replace('"$(id -u)" = 0', '"$(id -u)" = ' + str(os.geteuid()))
        source = source.replace('= 0:700', '= ' + str(os.geteuid()) + ':700')
        source = source.replace('= 0:600:1', '= ' + str(os.geteuid()) + ':600:1')
        self.control = self.base / 'k2-service'
        self.control.write_text(source)
        self.control.chmod(0o755)
        self.started = []
        self.addCleanup(self.stop_fixtures)

    def stop_fixtures(self):
        for pid in self.started:
            try:
                if Path(f'/proc/{pid}/exe').resolve() == self.daemon:
                    os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, FileNotFoundError):
                pass

    def run_control(self, operation, name='syslog', **environment):
        result = subprocess.run([str(self.control), name, operation], env=dict(os.environ, **environment),
                                capture_output=True, timeout=15)
        pid = self.folder / (name + '.pid')
        if pid.exists() and not pid.is_symlink():
            try:
                self.started.append(int(pid.read_text()))
            except ValueError:
                pass
        return result

    def test_start_status_restart_stop_and_lock_release(self):
        self.assertEqual(self.run_control('status').returncode, 3)
        self.assertEqual(self.run_control('start').returncode, 0)
        first = (self.folder / 'syslog.pid').read_text()
        self.assertEqual(self.run_control('start').returncode, 0)
        self.assertEqual((self.folder / 'syslog.pid').read_text(), first)
        self.assertEqual(self.run_control('status').returncode, 0)
        self.assertEqual(self.run_control('restart').returncode, 0)
        self.assertNotEqual((self.folder / 'syslog.pid').read_text(), first)
        self.assertEqual(self.run_control('stop').returncode, 0)
        self.assertEqual(self.run_control('status').returncode, 3)

    def test_unresponsive_service_is_killed_within_the_stop_deadline(self):
        self.assertEqual(self.run_control('start', K2_FIXTURE_IGNORE_TERM='1').returncode, 0)
        begin = time.monotonic()
        self.assertEqual(self.run_control('stop').returncode, 0)
        self.assertLess(time.monotonic() - begin, 9)
        self.assertEqual(self.run_control('status').returncode, 3)

    def test_failed_service_is_reported_without_an_automatic_restart_loop(self):
        self.assertNotEqual(self.run_control('start', K2_FIXTURE_EXIT='1').returncode, 0)
        self.assertEqual(self.run_control('status').returncode, 3)
        self.assertEqual(self.run_control('stop').returncode, 0)

    def test_stale_birth_stamp_does_not_signal_a_different_process_instance(self):
        self.assertEqual(self.run_control('start').returncode, 0)
        pid = int((self.folder / 'syslog.pid').read_text())
        (self.folder / 'syslog.birth').write_text('not-the-process-start-time\n')
        self.assertEqual(self.run_control('stop').returncode, 0)
        os.kill(pid, 0)
        self.assertEqual(Path(f'/proc/{pid}/exe').resolve(), self.daemon)

    def test_ssh_storage_preparation_failure_prevents_daemon_start(self):
        self.assertNotEqual(self.run_control('start', name='ssh').returncode, 0)
        self.assertFalse((self.folder / 'ssh.pid').exists())

    def test_unknown_names_and_unsafe_pid_links_are_rejected(self):
        self.assertEqual(self.run_control('start', name='../unsafe').returncode, 64)
        sentinel = self.base / 'preserved'
        sentinel.write_text('preserved')
        (self.folder / 'syslog.pid').symlink_to(sentinel)
        self.assertNotEqual(self.run_control('start').returncode, 0)
        self.assertEqual(sentinel.read_text(), 'preserved')
