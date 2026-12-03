# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise completion, deadline and log-before-reboot paths with inert commands."""
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'compatibility-check/runtime/minimal-linux/trial'


class MinimalReturn(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        for name in ('bin', 'private', 'log', 'proc/device-tree'):
            (self.folder / name).mkdir(parents=True)
        (self.folder / 'proc/device-tree/compatible').write_bytes(b'linux,dummy-virt\0')
        (self.folder / 'proc/cmdline').write_text(
            'root=/dev/vda7 k2_kernel_test=1 k2_slot_log=1 k2_minimal_trial=1\n')
        (self.folder / 'proc/mounts').write_text('/dev/vda7 / squashfs ro 0 0\n')
        (self.folder / 'private/storage-ready').write_text('protected\n')
        (self.folder / 'private/log-target').write_text('/dev/vda5\n')
        (self.folder / 'private/return-worker.pid').write_text('123\n')
        (self.folder / 'log/startup.log').write_text('startup fixture\n')
        (self.folder / 'log/hardware.log').write_text('screen test finished\n')
        self.tool('uname', 'echo 6.18.66-k2-unlocked-minimal')
        self.tool('id', 'echo 0')
        self.tool('dmesg', 'echo kernel-fixture')
        self.tool('sleep', 'echo sleep >>' + self.quote('events'))
        self.tool('slotlog', 'echo "$1" >>' + self.quote('events') +
                  '\ncat >' + self.quote('captured-log'))
        self.tool('reboot', 'cat ' + self.quote('console') + ' >' + self.quote('console-at-reboot') +
                  '\necho reboot >>' + self.quote('events'))
        source = SOURCE.read_text().replace('export PATH=/usr/sbin:/usr/bin:/sbin:/bin',
                                            'export PATH=' + str(self.folder / 'bin') + ':/usr/bin:/bin')
        for old, new in (('/proc/', str(self.folder / 'proc') + '/'),
                         ('/run/', str(self.folder) + '/'),
                         ('/dev/console', str(self.folder / 'console')),
                         ('/usr/sbin/k2-slotlog', str(self.folder / 'bin/slotlog')),
                         ('/sbin/reboot', str(self.folder / 'bin/reboot'))):
            source = source.replace(old, new)
        self.script = self.folder / 'trial'
        self.script.write_text(source)

    def quote(self, name):
        return shlex.quote(str(self.folder / name))

    def tool(self, name, body):
        path = self.folder / 'bin' / name
        path.write_text('#!/bin/sh\n' + body + '\n')
        path.chmod(0o700)

    def run_trial(self, mode):
        return subprocess.run(['/bin/sh', str(self.script), mode], capture_output=True, timeout=5)

    def test_completed_batch_skips_deadline_and_saves_final_evidence_before_reboot(self):
        self.assertEqual(self.run_trial('--complete').returncode, 0)
        self.assertFalse((self.folder / 'events').exists())
        self.assertEqual(self.run_trial('--worker').returncode, 0)
        self.assertEqual((self.folder / 'events').read_text().splitlines(), ['final', 'reboot'])
        log = (self.folder / 'captured-log').read_text()
        self.assertIn('screen test finished', log)
        self.assertIn('minimal-linux-return-after-checks', log)
        self.assertNotIn('minimal-linux-deadline-reached', log)

    def test_stalled_batch_keeps_independent_deadline(self):
        self.assertEqual(self.run_trial('--worker').returncode, 0)
        events = (self.folder / 'events').read_text().splitlines()
        self.assertEqual(events, ['sleep'] * 15 + ['final', 'reboot'])
        self.assertIn('minimal-linux-deadline-reached', (self.folder / 'captured-log').read_text())

    def test_worker_notices_completion_while_waiting(self):
        self.tool('sleep', 'echo sleep >>' + self.quote('events') +
                  '\nprintf "complete\\n" >' + self.quote('private/checks-complete'))
        self.assertEqual(self.run_trial('--worker').returncode, 0)
        self.assertEqual((self.folder / 'events').read_text().splitlines(), ['sleep', 'final', 'reboot'])

    def test_failed_final_logging_does_not_prevent_return(self):
        self.assertEqual(self.run_trial('--complete').returncode, 0)
        self.tool('slotlog', 'echo final-failed >>' + self.quote('events') + '\nexit 1')
        self.assertEqual(self.run_trial('--worker').returncode, 0)
        self.assertEqual((self.folder / 'events').read_text().splitlines(), ['final-failed', 'reboot'])
        self.assertIn('final-log-unavailable', (self.folder / 'console-at-reboot').read_text())

    def test_unprotected_or_unstarted_trial_cannot_signal_completion(self):
        for name in ('storage-ready', 'log-target', 'return-worker.pid'):
            path = self.folder / 'private' / name
            saved = path.read_bytes()
            path.unlink()
            self.assertNotEqual(self.run_trial('--complete').returncode, 0)
            self.assertFalse((self.folder / 'private/checks-complete').exists())
            path.write_bytes(saved)
        (self.folder / 'proc/mounts').write_text('/dev/vda7 / squashfs rw 0 0\n')
        self.assertNotEqual(self.run_trial('--complete').returncode, 0)
        self.assertFalse((self.folder / 'private/checks-complete').exists())
