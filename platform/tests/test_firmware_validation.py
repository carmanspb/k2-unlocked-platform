"""Candidate hardware checks never open a real device or execute kexec."""
import json
import os
import stat
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

ROOT = Path(__file__).resolve().parents[2]
UPDATE = ROOT / 'platform/update'
sys.path[:0] = [str(UPDATE), str(ROOT / 'shared'), str(ROOT / 'compatibility-check/runtime')]
import firmware_validation as validation
import firmware_probes as probes
import firmware_ram as ram

PANEL = 'gc9503cv_ue_480_800'


class DiagnosticMarkers(unittest.TestCase):
    def test_console_only_writes_verified_kernel_character_device(self):
        for mode, device, expected in ((stat.S_IFCHR, os.makedev(1, 11), True),
                                       (stat.S_IFREG, 0, False),
                                       (stat.S_IFCHR, os.makedev(1, 3), False)):
            with (self.subTest(mode=mode, device=device), patch.object(os, 'open', return_value=7) as opening,
                  patch.object(os, 'fstat', return_value=Mock(st_mode=mode, st_rdev=device)),
                  patch.object(os, 'write') as write, patch.object(os, 'close') as close):
                validation.console_marker('safe stage')
                self.assertEqual(write.called, expected)
                if expected:
                    write.assert_called_once_with(7, b'<6>K2 upgrade: safe stage\n')
                opening.assert_called_once_with('/dev/kmsg', os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
                close.assert_called_once_with(7)
        with patch.object(os, 'open', side_effect=OSError('unavailable')):
            validation.console_marker('safe stage')

    def test_failure_class_excludes_raw_exception_text(self):
        errors = (OSError(5, 'private', 'secret'), subprocess.CalledProcessError(7, ['private'], 'secret'),
                  ValueError('private'), RuntimeError('secret'), KeyboardInterrupt())
        self.assertEqual([validation.failure_class(error) for error in errors],
                         ['OS error (errno=5)', 'command failed (exit=7)', 'verification failed',
                          'unexpected return', 'operation interrupted'])


def tree(model, pro=b'', extra=b''):
    strings = b'compatible\0creality,k2pro-dtb\0'
    def prop(index, data):
        return struct.pack('>3I', 3, len(data), index) + data + bytes(-len(data) % 4)
    body = struct.pack('>I', 1) + bytes(4) + prop(0, validation.MODELS[model] + b'\0')
    if pro:
        body += prop(11, pro)
    body += struct.pack('>2I', 2, 9)
    start = 56 + len(extra)
    names = start + len(body)
    return struct.pack('>10I', 0xd00dfeed, names + len(strings), start, names, 40, 17, 16, 0,
                       len(strings), len(body)) + extra + bytes(16) + body + strings


def image():
    plus = tree('k2-plus', tree('k2-pro'))
    header = bytearray(2048)
    struct.pack_into('<I', header, 8, 64 + len(plus))
    struct.pack_into('<I', header, 1648, len(plus))
    kernel = bytearray(64)
    struct.pack_into('<I', kernel, 44, 64)
    return header + (kernel + plus).ljust(2048, b'\0') + plus


class Validation(unittest.TestCase):
    def setUp(self):
        self.mount = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(validation, 'inventory', return_value={'USB': 'unknown'}))

    def test_extra_embedded_tree_does_not_change_active_hardware(self):
        active = {('/', 'compatible'): b'creality,k2plus'}
        candidate = {**active, ('/', 'creality,k2-dtb'): b'base', ('/', 'creality,k2pro-dtb'): b'pro'}
        with patch.object(validation, 'properties', side_effect=[active, candidate]):
            self.assertEqual(validation.hardware_digest(b'current'), validation.hardware_digest(b'new'))
        with self.assertRaisesRegex(ValueError, 'Ambiguous printer model'):
            validation.model_for(b'creality,k2\0allwinner,sun8i-t113s\0')

    def test_handoff_preserves_reservations_and_binds_report(self):
        for model, panel in [('k2-plus', PANEL), ('k2-pro', 'st7701_9bit_mipi_tjc_480_800')]:
            current = tree(model, extra=struct.pack('>QQ', 128, 64))
            selected, digest = validation.prepare(self.mount, image(), current, ['lcm_id=' + panel])
            self.assertIn([128, 64], validation.device_tree.tree_description(selected)['reservations'])
            report = validation.resume(self.mount, 'k2_hw=' + digest)
            self.assertEqual(report['model'], model)
            self.assertEqual(report['tree'], validation.hardware_digest(selected))
            (self.mount / 'K2-update-report.json').write_text('{}')
            with self.assertRaises(ValueError):
                validation.resume(self.mount, 'k2_hw=' + digest)

    def test_mismatched_panel_and_different_loader_tree_block(self):
        bad = image()
        bad[bad.rindex(b'creality,k2pro')] = 65
        for boot, model in [(image(), 'k2-pro'), (bad, 'k2-plus')]:
            with self.assertRaises(ValueError):
                validation.prepare(self.mount, boot, tree(model), ['lcm_id=' + PANEL])
            with zipfile.ZipFile(self.mount / 'K2-update-report.zip') as z:
                self.assertIn('Blocked', json.loads(z.read('report.json'))['status'])
                self.assertIn(b'failed', z.read('report.txt'))
                self.assertTrue(z.read('report.txt').startswith(b'K2 firmware upgrade\n'))
                self.assertIn(b'UPGRADE CHECKS', z.read('report.txt'))

    def test_interrupted_report_uses_upgrade_wording_without_changing_status(self):
        report = {'hardware': {}, 'checks': {}}
        status = 'Update interrupted. Check K2-upgrade.log'
        validation.save(self.mount, report, status)
        self.assertEqual(json.loads((self.mount / 'K2-update-report.json').read_text())['status'], status)
        self.assertIn('Status: Upgrade interrupted. Check K2-upgrade.log',
                      (self.mount / 'K2-update-report.txt').read_text())

    def test_regressions_stop_updates_but_camera_is_a_warning(self):
        dt = tree('k2-plus')
        report = dict(tree=validation.hardware_digest(dt), model='k2-plus', network=[],
                      hardware={'LCD': PANEL, 'USB': 'unknown'}, checks={})
        self.enterContext(patch.object(Path, 'read_bytes', return_value=dt))
        self.enterContext(patch.object(probes.time, 'sleep'))
        panel = ['k2-panel-enabled=' + PANEL]
        for evidence, name in [([[]], 'LCD'), ([panel] + [[]] * 6, 'multitouch')]:
            with patch.object(probes, 'probe', side_effect=evidence), self.assertRaisesRegex(ValueError, name):
                probes.validate(report, self.mount, 'k2-plus')
        with patch.object(probes, 'probe', side_effect=[panel, ['found'], []]):
            probes.validate(report, self.mount, 'k2-plus')
        self.assertEqual(report['checks']['Chamber camera capture'], 'warning')
        report['network'] = ['missing-device']
        with patch.object(probes, 'probe', side_effect=[panel, ['found']]), self.assertRaisesRegex(ValueError, 'driver'):
            probes.validate(report, self.mount, 'k2-plus')
        with self.assertRaisesRegex(ValueError, 'device tree'):
            probes.validate(report, self.mount, 'k2-pro')

    def test_regression_precedes_extraction_boot_selection_and_writes(self):
        validate = self.enterContext(patch.object(ram, 'validate_storage', return_value=(None, 'B')))
        extract = self.enterContext(patch.object(ram, 'extract'))
        install = self.enterContext(patch.object(ram, 'install'))
        report = {'checks': {}}
        with patch.object(probes, 'validate', side_effect=ValueError('Missing touchscreen')):
            with self.assertRaisesRegex(ValueError, 'touchscreen'):
                ram.validate_and_install(None, {'model': 'k2-plus'}, 'B', 'A', report)
        validate.assert_called_once()
        extract.assert_not_called()
        install.assert_not_called()

    def test_legacy_launcher_can_load_first_member_in_isolation(self):
        pack = runpy.run_path(str(UPDATE / 'pack-firmware-ram.py'))
        path = self.mount / 'handoff.py'
        path.write_bytes(pack['launcher']())
        self.assertLessEqual(path.stat().st_size, 65536)
        result = subprocess.run([sys.executable, '-IB', path, self.mount / 'missing.zip', 'bad'],
                                capture_output=True, cwd=self.mount)
        self.assertIn(b'FileNotFoundError', result.stderr)
        self.assertNotIn(b'ImportError', result.stderr)
        subprocess.run(['sh', '-n'], input=pack['probe_script'](), check=True)
