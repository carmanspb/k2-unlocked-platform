"""Run the optional hardware orchestrator with inert tools and disposable mounts."""
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class HardwareCheck(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        for name in ('bin', 'private', 'log', 'etc'):
            (self.folder / name).mkdir()
        (self.folder / 'private/storage-ready').write_text('protected\n')
        (self.folder / 'private/network-ready').write_text('qualified\n')
        (self.folder / 'etc/peripheral-batch').write_text('guarded-peripheral-batch-v1\n')
        (self.folder / 'mounts').write_text('/dev/fixture / squashfs ro 0 0\n')
        self.tool('uname', 'echo 6.18.37-k2-unlocked-minimal')
        self.tool('id', 'echo 0')
        self.tool('nslookup', 'exit 0')
        self.tool('wget', 'printf "Example Domain\\n" >' + shlex.quote(str(self.folder / 'private/internet-check.html')))
        self.tool('peripherals', 'echo "$1" >>' + shlex.quote(str(self.folder / 'calls')) +
                  '\necho uvc-camera-not-enumerated')
        self.tool('trial', 'echo "$1" >>' + shlex.quote(str(self.folder / 'completion')))
        source = (ROOT / 'tools/kernel-test/runtime/minimal-linux/hardware-check').read_text()
        source = source.replace('export PATH=/usr/sbin:/usr/bin:/sbin:/bin',
                                'export PATH=' + str(self.folder / 'bin') + ':/usr/bin:/bin')
        for original, replacement in (('/run/private', self.folder / 'private'),
                                      ('/run/log', self.folder / 'log'),
                                      ('/etc/k2-unlocked', self.folder / 'etc'),
                                      ('/proc/mounts', self.folder / 'mounts'),
                                      ('/usr/sbin/k2-peripherals', self.folder / 'bin/peripherals'),
                                      ('/usr/sbin/k2-minimal-trial', self.folder / 'bin/trial')):
            source = source.replace(original, str(replacement))
        self.script = self.folder / 'check'
        self.script.write_text(source)

    def tool(self, name, source):
        path = self.folder / 'bin' / name
        path.write_text('#!/bin/sh\n' + source + '\n')
        path.chmod(0o700)

    def run_check(self, mode):
        return subprocess.run(['/bin/sh', str(self.script), mode], capture_output=True, timeout=8)

    def test_boot_splash_needs_storage_protection_but_not_network(self):
        (self.folder / 'private/network-ready').unlink()
        self.assertEqual(self.run_check('--boot-display').returncode, 0)
        self.assertEqual((self.folder / 'calls').read_text(), '--splash\n')
        self.assertFalse((self.folder / 'completion').exists())
        self.assertNotEqual(self.run_check('--screen-test').returncode, 0)
        (self.folder / 'private/storage-ready').unlink()
        self.assertNotEqual(self.run_check('--boot-display').returncode, 0)

    def test_screen_test_does_not_run_camera_or_virtual_input(self):
        self.assertEqual(self.run_check('--screen-test').returncode, 0)
        self.assertEqual((self.folder / 'calls').read_text(), '--screen-test\n')
        self.assertEqual((self.folder / 'completion').read_text(), '--complete\n')

    def test_screen_failure_or_timeout_still_requests_return_and_preserves_failure(self):
        for status in (1, 124):
            self.tool('peripherals', 'exit ' + str(status))
            self.assertEqual(self.run_check('--screen-test').returncode, status)
            self.assertIn('screen-test-complete exit=' + str(status), self.log())
        self.assertEqual((self.folder / 'completion').read_text().splitlines(), ['--complete'] * 2)

    def log(self):
        path = self.folder / 'log/hardware.log'
        return path.read_text() if path.exists() else ''

    def test_local_checks_use_separate_modes_without_claiming_success(self):
        self.assertEqual(self.run_check('--local').returncode, 0)
        self.assertEqual((self.folder / 'calls').read_text().splitlines(),
                         ['--camera', '--touch-info', '--display'])
        self.assertIn('hardware-checks-complete', self.log())
        self.assertIn('uvc-camera-not-enumerated', self.log())
        self.assertFalse((self.folder / 'completion').exists())
        self.assertNotIn('passed', self.log())

    def test_unprotected_roots_or_missing_gates_never_call_peripherals(self):
        for mounts in ('/dev/fixture / squashfs rw 0 0\n',
                       '/dev/fixture / squashfs ro 0 0\n/dev/stock /overlay ext4 rw 0 0\n'):
            (self.folder / 'mounts').write_text(mounts)
            self.assertNotEqual(self.run_check('--local').returncode, 0)
            self.assertFalse((self.folder / 'calls').exists())
        (self.folder / 'mounts').write_text('/dev/fixture / squashfs ro 0 0\n')
        (self.folder / 'private/network-ready').unlink()
        self.assertNotEqual(self.run_check('--local').returncode, 0)
        self.assertFalse((self.folder / 'calls').exists())

    def test_internet_requires_both_dns_and_expected_http_content(self):
        self.assertEqual(self.run_check('--internet').returncode, 0)
        self.assertIn('minimal-linux-internet-http-passed', self.log())
        (self.folder / 'log/hardware.log').unlink()
        self.tool('wget', 'exit 1')
        self.assertNotEqual(self.run_check('--internet').returncode, 0)
        self.assertNotIn('internet-http-passed', self.log())
        self.tool('nslookup', 'exit 1')
        (self.folder / 'log/hardware.log').unlink()
        self.assertNotEqual(self.run_check('--internet').returncode, 0)
        self.assertEqual(self.log(), '')

    def test_unknown_mode_is_rejected(self):
        self.assertEqual(self.run_check('--controller').returncode, 64)
        self.assertFalse((self.folder / 'calls').exists())

    def test_preflight_checks_gates_without_probing_devices(self):
        self.assertEqual(self.run_check('--preflight').returncode, 0)
        self.assertFalse((self.folder / 'calls').exists())
        self.assertEqual(self.log(), '')
