"""Startup wiring with synthetic paths and stubbed privileged operations."""
import os
import re
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class SystemStartup(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.log = self.base / 'calls'
        for name in ('bin', 'etc/k2-platform', 'proc', 'root'):
            (self.base / name).mkdir(parents=True)
        (self.base / 'etc/k2-platform/image-profile').write_text('system\n')
        (self.base / 'proc/mounts').write_text('root / squashfs ro 0 0\n')
        for name in ('mount', 'mdev', 'hostname', 'ip'):
            self.script(self.base / 'bin' / name,
                'printf "%s\\n" "' + name + ' $*" >>"$K2_FIXTURE_CALLS"\n')
        self.script(self.base / 'service',
            'printf "%s\\n" "service $*" >>"$K2_FIXTURE_CALLS"\n')
        self.script(self.base / 'state-check',
            'printf "state-check\\n" >>"$K2_FIXTURE_CALLS"\nexit "${K2_FIXTURE_STATE_RESULT:-0}"\n')
        source = (ROOT / 'rootfs/profiles/system/overlay/usr/sbin/k2-platform-init').read_text()
        mapping = {path: str(self.base) + path for path in
            ('/etc/k2-platform', '/proc/mounts', '/dev/pts', '/dev/shm', '/run', '/tmp')}
        mapping.update({'/usr/sbin/k2-service': str(self.base / 'service'),
            '/usr/libexec/k2-platform/storage-activate': str(self.base / 'activate'),
            '/usr/libexec/k2-platform/state-check': str(self.base / 'state-check')})
        # A single pass cannot relocate an already inserted temporary prefix.
        source = re.sub('|'.join(re.escape(path) for path in sorted(mapping, key=len, reverse=True)),
                        lambda match: mapping[match[0]], source)
        source = source.replace('export PATH=', 'export PATH=' + str(self.base / 'bin') + ':')
        source = source.replace('"$(id -u)" = 0', '"$(id -u)" = ' + str(os.geteuid()))
        source = source.replace('= 0:755:1', '= ' + str(os.geteuid()) + ':755:1')
        self.init = self.base / 'init'
        self.init.write_text(source)
        self.init.chmod(0o755)

    def script(self, path, text):
        path.write_text('#!/bin/sh\n' + text)
        path.chmod(0o755)

    def activate(self):
        self.script(self.base / 'activate',
            'printf "configured-node\\n" >"$K2_FIXTURE_CONFIG"\nexit "${K2_FIXTURE_ACTIVATE_RESULT:-0}"\n')

    def start(self, **environment):
        return subprocess.run([str(self.init), 'start'], capture_output=True, timeout=15,
            env=dict(os.environ, K2_FIXTURE_CALLS=str(self.log),
                K2_FIXTURE_CONFIG=str(self.base / 'run/k2-platform/storage/config/hostname'), **environment))

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_generic_image_starts_logging_but_never_opens_ssh(self):
        self.assertEqual(self.start().returncode, 0)
        self.assertIn('service syslog start', self.calls())
        self.assertIn('service klog start', self.calls())
        self.assertNotIn('service ssh start', self.calls())
        self.assertNotIn('state-check', self.calls())

    def test_activation_and_storage_check_both_gate_ssh(self):
        self.activate()
        self.assertEqual(self.start().returncode, 0)
        self.assertIn('state-check', self.calls())
        self.assertIn('hostname configured-node', self.calls())
        self.assertIn('service ssh start', self.calls())

    def test_failed_activation_cannot_open_ssh_even_after_partial_mount_preparation(self):
        self.activate()
        self.assertEqual(self.start(K2_FIXTURE_ACTIVATE_RESULT='1').returncode, 0)
        self.assertTrue((self.base / 'run/k2-platform/storage/config/hostname').exists())
        self.assertNotIn('service ssh start', self.calls())
        self.assertNotIn('state-check', self.calls())

    def test_invalid_storage_after_successful_activation_keeps_ssh_closed(self):
        self.activate()
        self.assertEqual(self.start(K2_FIXTURE_STATE_RESULT='1').returncode, 0)
        self.assertIn('state-check', self.calls())
        self.assertNotIn('service ssh start', self.calls())

    def test_missing_profile_marker_prevents_all_startup_operations(self):
        (self.base / 'etc/k2-platform/image-profile').unlink()
        self.assertNotEqual(self.start().returncode, 0)
        self.assertEqual(self.calls(), [])
