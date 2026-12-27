# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise recovery and archive boundaries with disposable files and mocked blocks."""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.package = Path(self.temp.name)
        self.state = self.package / 'state'
        self.state.mkdir(mode=0o700)
        baseline = load('workflow_baseline', ROOT / 'shared/baseline.py')
        with mock.patch.dict(sys.modules, baseline=baseline):
            self.engine = load('workflow_test', ROOT / 'platform/diagnostics/workflow.py')
        self.original = {'serial_number': '00000000000001', 'network': {}, 'privacy': 'Synthetic identifiers',
                         'boot_id': 'original-boot', 'kernel_sha256': {'bootA': 'a' * 64}}
        self.backup = b'backup' * 20
        self.original['kernel_sha256']['bootB'] = hashlib.sha256(self.backup).hexdigest()
        (self.state / 'baseline.json').write_text(json.dumps(self.original))
        (self.package / 'qualification.json').write_text(json.dumps({'kernel_build': 'fixture-kernel'}))
        self.environment = {'boot_partition': 'bootA', 'root_partition': 'rootfsA', 'boot_normal': 'run stock_boot',
                            'boot_fastboot': 'fastboot', 'private_factory_value': 'must-not-enter-issue-zip'}

    def test_idle_guard_checks_extruder_motion_and_queries_only_required_fields(self):
        engine = self.engine
        sample = {'webhooks': {'state': 'ready'}, 'print_stats': {'state': 'standby'},
                  'idle_timeout': {'state': 'Ready'}, 'motion_report': {'live_velocity': 0, 'live_extruder_velocity': 0},
                  'extruder': {'target': 0}, 'heater_bed': {'target': 0}, 'heater_generic chamber_heater': {'target': 0}}
        def response(*args, **kwargs):
            stream = io.BytesIO(json.dumps({'result': {'status': sample}}).encode())
            return contextlib.closing(stream)
        with mock.patch.object(engine.urllib.request, 'urlopen', side_effect=response) as query:
            engine.idle()
            self.assertIn('print_stats=state', query.call_args.args[0])
            self.assertIn('live_extruder_velocity', query.call_args.args[0])
            sample['motion_report']['live_extruder_velocity'] = 1.0
            with self.assertRaisesRegex(ValueError, 'moving'):
                engine.idle()
            del sample['motion_report']['live_extruder_velocity']
            with self.assertRaisesRegex(ValueError, 'telemetry'):
                engine.idle()

    def test_openklipper_idle_retries_refusal_only(self):
        status = {'webhooks': {'state': 'ready'}, 'print_stats': {'state': 'standby'},
                  'idle_timeout': {'state': 'Ready'},
                  'motion_report': {'live_velocity': 0.0, 'live_extruder_velocity': 0.0},
                  'extruder': {'target': 0}, 'heater_bed': {'target': 0},
                  'heater_generic chamber_heater': {'target': 0}}
        def response():
            return io.BytesIO(json.dumps({'result': {'status': status}}).encode())
        refused = urllib.error.URLError(ConnectionRefusedError())
        with mock.patch('urllib.request.urlopen', side_effect=[refused, response()]) as query:
            self.engine.idle()
            self.assertEqual([call.args[0].split('/')[2] for call in query.call_args_list],
                             ['127.0.0.1:7125', '127.0.0.1:7126'])
        status['print_stats']['state'] = 'printing'
        with mock.patch('urllib.request.urlopen', side_effect=[response(), response()]) as query:
            with self.assertRaisesRegex(ValueError, 'printing'):
                self.engine.idle()
            self.assertEqual(query.call_count, 1)
        with mock.patch('urllib.request.urlopen', side_effect=[refused, response()]):
            with self.assertRaisesRegex(ValueError, 'printing'):
                self.engine.idle()
        for failure in (TimeoutError(), ConnectionResetError(), urllib.error.URLError(TimeoutError()),
                        urllib.error.HTTPError('local', 401, 'unauthorized', {}, io.BytesIO()), io.BytesIO(b'{')):
            with mock.patch('urllib.request.urlopen', side_effect=[failure, response()]) as query:
                with self.assertRaises((OSError, ValueError)):
                    self.engine.idle()
                self.assertEqual(query.call_count, 1)

    def test_qualified_status_port_preserves_heater_guard_and_never_falls_back(self):
        engine = self.engine
        sample = {'webhooks': {'state': 'ready'}, 'print_stats': {'state': 'standby'},
                  'idle_timeout': {'state': 'Ready'}, 'motion_report': {'live_velocity': 0, 'live_extruder_velocity': 0},
                  'extruder': {'target': 250}, 'heater_bed': {'target': 0}, 'heater_generic chamber_heater': {'target': 0}}
        def response(*args, **kwargs):
            return contextlib.closing(io.BytesIO(json.dumps({'result': {'status': sample}}).encode()))
        qualification = self.package / 'qualification.json'
        qualification.write_text(json.dumps({'moonraker_port': 7126}))
        with mock.patch.object(engine.urllib.request, 'urlopen', side_effect=response) as query:
            with self.assertRaisesRegex(ValueError, 'heater'):
                engine.idle(self.package)
            self.assertEqual(query.call_count, 1)
            self.assertTrue(query.call_args.args[0].startswith('http://127.0.0.1:7126/'))
            sample['extruder']['target'] = 0
            engine.idle(self.package)
        for port in (80, True, '7126', 7127):
            qualification.write_text(json.dumps({'moonraker_port': port}))
            with mock.patch.object(engine.urllib.request, 'urlopen') as query:
                with self.assertRaisesRegex(ValueError, 'status port'):
                    engine.idle(self.package)
                query.assert_not_called()
        with mock.patch.object(engine.urllib.request, 'urlopen', side_effect=OSError('unavailable')) as query:
            with self.assertRaises(OSError):
                engine.idle()
            self.assertEqual(query.call_count, 1)

    def test_owned_recovery_can_relax_inactive_hash_but_never_original_hash(self):
        engine = self.engine
        tree = b'fixture-stock-tree'
        sample = {'errors': [], 'model': 'Fixture', 'compatible': ['fixture,board'], 'kernel': 'stock-fixture',
                  'root': '/dev/mmcblk0p6', 'serial_number': '00000000000001', 'partitions': {},
                  'kernel_sha256': {'bootA': 'a' * 64, 'bootB': 'b' * 64},
                  'network': {'wlan0': {'address': '02:00:00:00:00:01'}},
                  'boot_settings': {'bootcmd': 'run setargs_nand boot_normal',
                    'boot_normal': 'sunxi_flash read 43000000 ${boot_partition};bootm 43000000',
                    'boot_partition': 'bootA', 'root_partition': 'rootfsA', 'boot_fastboot': 'fastboot'}}
        q = {'schema': 1, 'normal_slot': 'A', 'stock': json.loads(json.dumps(sample)),
             'stock_mac': '02:00:00:00:00:01', 'stock_fdt_sha256': hashlib.sha256(tree).hexdigest()}
        with mock.patch.object(engine, 'read_json', return_value=q), mock.patch.object(engine, 'FLAG') as flag, \
                mock.patch.object(engine, 'Path') as path, mock.patch.object(engine, 'idle') as idle:
            flag.read_text.return_value = '0x0'
            path.return_value.read_bytes.return_value = tree
            sample['kernel_sha256']['bootB'] = 'c' * 64
            with self.assertRaises(ValueError):
                engine.qualified_stock(self.package, sample)
            engine.qualified_stock(self.package, sample, allow_inactive_changes=True)
            idle.assert_called_once()
            sample['kernel_sha256']['bootA'] = 'd' * 64
            with self.assertRaisesRegex(ValueError, 'Original kernel A'):
                engine.qualified_stock(self.package, sample, allow_inactive_changes=True)

    def test_block_size_request_uses_native_size_t_with_64_bit_result(self):
        for width, request in ((4, 0x80041272), (8, 0x80081272)):
            with self.subTest(pointer_bytes=width), mock.patch.object(self.engine.struct, 'calcsize', return_value=width), mock.patch.object(self.engine.fcntl, 'ioctl', return_value=struct.pack('Q', self.engine.SIZE)) as ioctl:
                self.assertEqual(self.engine.block_size(7), self.engine.SIZE)
                ioctl.assert_called_once_with(7, request, bytes(8))

    def test_peripheral_preflight_uses_live_panel_selection_not_image_default(self):
        values = {'lcd_used':1,'lcd_x':480,'lcd_y':800,'lcd_dclk_freq':25,'lcd_hbp':20,
                  'lcd_ht':510,'lcd_hspw':10,'lcd_vbp':24,'lcd_vt':844,'lcd_vspw':4,
                  'lcd_hv_clk_phase':2,'lcd_hv_sync_polarity':0}
        fields = {key:struct.pack('>I',value) for key,value in values.items()}
        fields['lcd_driver_name'] = b'gc9503cv_ue_480_800\0'
        for n,cells in enumerate(((4,13,0),(1,11,0),(1,10,0),(1,12,1),(1,9,0))):
            fields['lcd_gpio_'+str(n)] = struct.pack('>4I',19,*cells)
        read = lambda path: fields[path.rsplit('/',1)[1]]
        self.engine.check_stock_panel('stock-1.1.8.0-gc9503-rgb', read)
        fields['lcd_driver_name'] = b'st7701_9bit_spi_tjc_480_800\0'
        with self.assertRaises(ValueError):
            self.engine.check_stock_panel('stock-1.1.8.0-gc9503-rgb', read)
        with self.assertRaises(ValueError):
            self.engine.check_stock_panel('unknown', read)

    def staging(self):
        for name in ('backup-verified', 'staging-started'):
            (self.state / name).write_text('1')
        for name in ('bootB.backup', 'env.backup', 'env-redund.backup'):
            (self.state / name).write_bytes(self.backup)
        (self.state / 'environment.json').write_text(json.dumps(self.environment))
        (self.package / 'boot.img').write_bytes(b'x' * (self.engine.OFFSET + self.engine.PAGE))

    def report(self, final='', restoration_fails=False, manual_recovery=False):
        engine = self.engine
        tools = mock.Mock()
        tools.recover_record.side_effect = lambda data, final=False: (self.final if final else b'early')
        self.final = final.encode()
        after = (self.package / 'boot.img').read_bytes()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(engine, 'original_stock', return_value=(self.original, dict(self.original, boot_id='returned-boot'))))
            stack.enter_context(mock.patch.object(engine, 'slot_tools', return_value=tools))
            stack.enter_context(mock.patch.object(engine, 'environment', side_effect=[dict(self.environment, **engine.UPDATES), self.environment]))
            stack.enter_context(mock.patch.object(engine, 'read_block', return_value=after))
            writes = stack.enter_context(mock.patch.object(engine, 'write_b', side_effect=ValueError('readback failed') if restoration_fails else None))
            self.last_writes = writes
            sets = stack.enter_context(mock.patch.object(engine, 'set_environment'))
            stack.enter_context(mock.patch.object(engine.baseline.Stock, 'sha256', return_value='a' * 64))
            stack.enter_context(mock.patch.object(engine, 'FLAG'))
            engine.FLAG.read_text.return_value = '0x0'
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            code = engine.report(self.package, self.state, manual_recovery=manual_recovery)
        return code, writes, sets

    def test_start_commits_backups_before_any_inactive_kernel_write(self):
        engine = self.engine
        (self.package / 'boot.img').write_bytes(b'candidate')
        events = []
        flag = mock.Mock()
        flag.read_text.return_value = '0x5f'
        def write(data):
            self.assertTrue((self.state / 'backup-verified').exists())
            self.assertTrue((self.state / 'staging-started').exists())
            self.assertEqual((self.state / 'bootB.backup').read_bytes(), self.backup)
            events.append('inactive-write')
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(engine.baseline, 'capture', return_value=self.original))
            stack.enter_context(mock.patch.object(engine, 'qualified_stock'))
            stack.enter_context(mock.patch.object(engine, 'environment', side_effect=[self.environment, self.environment, self.environment, dict(self.environment, **engine.UPDATES)]))
            stack.enter_context(mock.patch.object(engine, 'read_block', return_value=self.backup))
            stack.enter_context(mock.patch.object(engine, 'write_b', side_effect=write))
            sets = stack.enter_context(mock.patch.object(engine, 'set_environment', side_effect=lambda value: events.append('trial-handlers')))
            stack.enter_context(mock.patch.object(engine.baseline.Stock, 'sha256', return_value='a' * 64))
            stack.enter_context(mock.patch.object(engine, 'idle'))
            stack.enter_context(mock.patch.object(engine, 'FLAG', flag))
            stack.enter_context(mock.patch.object(engine.os, 'sync'))
            reboot = stack.enter_context(mock.patch.object(engine.subprocess, 'Popen'))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            self.assertEqual(engine.start(self.package, self.state,
                {'accepted': True, 'serial_number': self.original['serial_number']}), 0)
        self.assertEqual(events, ['inactive-write', 'trial-handlers'])
        self.assertTrue((self.state / 'trial-requested').exists())
        sets.assert_called_once_with(engine.UPDATES)
        flag.write_text.assert_called_once_with('bootloader\n')
        self.assertEqual(reboot.call_args.args[0], ['/sbin/reboot'])

    def test_missing_final_evidence_is_inconclusive_but_original_is_restored(self):
        self.staging()
        code, writes, sets = self.report()
        self.assertEqual(code, 1)
        writes.assert_called_once_with(self.backup)
        sets.assert_called_once_with({'k2_diag_load': None, 'k2_diag_boot': None, 'boot_fastboot': 'fastboot'})
        result = json.loads((self.package / 'report.json').read_text())
        self.assertEqual(result['status'], 'inconclusive')
        self.assertFalse(result['checks']['final_record'])
        with zipfile.ZipFile(self.package / 'issue.zip') as archive:
            self.assertFalse(any('backup' in name or 'environment' in name for name in archive.namelist()))
            self.assertNotIn(b'must-not-enter-issue-zip', b''.join(archive.read(name) for name in archive.namelist()))
        self.assertFalse((self.state / 'bootB.backup').exists())

    def test_completed_window_passes_only_after_verified_restoration(self):
        self.staging()
        code, _, _ = self.report('kernel-release-fixture-kernel\nkernel-test-checks-complete\nkernel-test-reboot-requested\n')
        self.assertEqual(code, 0)
        self.assertFalse((self.package / 'issue.zip').exists())
        self.assertTrue((self.state / 'restoration-verified').exists())

    def test_manual_recovery_fails_overall_workflow_even_when_kernel_checks_pass(self):
        self.staging()
        code, _, _ = self.report('kernel-release-fixture-kernel\nkernel-test-checks-complete\nkernel-test-reboot-requested\n', manual_recovery=True)
        result = json.loads((self.package / 'report.json').read_text())
        self.assertEqual(code, 1)
        self.assertEqual(result['kernel_checks_status'], 'passed')
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['recovery']['automatic_return'], 'failed')
        self.assertTrue((self.package / 'issue.zip').is_file())
        self.assertFalse((self.state / 'bootB.backup').exists())

    def test_manual_recovery_can_be_recorded_on_a_repeated_report(self):
        self.staging()
        self.report('kernel-release-fixture-kernel\nkernel-test-checks-complete\nkernel-test-reboot-requested\n')
        code, writes, _ = self.report(manual_recovery=True)
        self.assertEqual(code, 1)
        writes.assert_not_called()
        result = json.loads((self.package / 'report.json').read_text())
        self.assertEqual(result['kernel_checks_status'], 'passed')
        self.assertTrue(result['recovery']['manual_power_cycle_required'])
        self.assertTrue((self.package / 'issue.zip').exists())

    def test_failed_restoration_keeps_all_private_backups(self):
        self.staging()
        with self.assertRaises(ValueError):
            self.report(restoration_fails=True)
        for name in ('bootB.backup', 'env.backup', 'env-redund.backup', 'environment.json'):
            self.assertTrue((self.state / name).is_file())
        self.assertFalse((self.state / 'restoration-verified').exists())

    def test_report_retry_preserves_assessment_after_environment_restore_failure(self):
        self.staging()
        engine = self.engine
        candidate = (self.package / 'boot.img').read_bytes()
        storage = [candidate]
        final = b'kernel-release-fixture-kernel\nkernel-test-checks-complete\nkernel-test-reboot-requested\n'
        tools = mock.Mock()
        tools.recover_record.side_effect = lambda data, final=False: final_record if final else b'early'
        final_record = final
        def restore(data):
            # The assessment must be durable before evidence is overwritten.
            self.assertTrue((self.state / 'trial-assessment.json').is_file())
            storage[0] = data
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(engine, 'original_stock', return_value=(self.original, dict(self.original, boot_id='returned-boot'))))
            stack.enter_context(mock.patch.object(engine, 'slot_tools', return_value=tools))
            stack.enter_context(mock.patch.object(engine, 'read_block', side_effect=lambda *args: storage[0]))
            stack.enter_context(mock.patch.object(engine, 'write_b', side_effect=restore))
            stack.enter_context(mock.patch.object(engine, 'environment', return_value=self.environment))
            sets = stack.enter_context(mock.patch.object(engine, 'set_environment', side_effect=[OSError('transient environment failure'), None]))
            stack.enter_context(mock.patch.object(engine.baseline.Stock, 'sha256', return_value='a' * 64))
            stack.enter_context(mock.patch.object(engine, 'FLAG'))
            engine.FLAG.read_text.return_value = '0x0'
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            with self.assertRaises(OSError):
                engine.report(self.package, self.state)
            self.assertEqual(storage[0], self.backup)
            self.assertTrue((self.state / 'bootB.backup').is_file())
            self.assertFalse((self.state / 'restoration-verified').exists())
            self.assertEqual(engine.report(self.package, self.state), 0)
        result = json.loads((self.package / 'report.json').read_text())
        self.assertEqual(result['status'], 'passed')
        self.assertTrue(result['checks']['outside_log_window_unchanged'])
        self.assertTrue(result['checks']['final_record'])
        self.assertEqual(tools.recover_record.call_count, 2)
        self.assertEqual(sets.call_count, 2)
        self.assertFalse((self.package / 'issue.zip').exists())
        self.assertFalse((self.state / 'bootB.backup').exists())

    def test_assessment_save_failure_refuses_restoration_writes(self):
        self.staging()
        with mock.patch.object(self.engine.baseline, 'save', side_effect=OSError('state disk full')):
            with self.assertRaises(OSError):
                self.report()
        self.last_writes.assert_not_called()
        self.assertTrue((self.state / 'bootB.backup').exists())
        self.assertFalse((self.state / 'restoration-verified').exists())

    def test_pending_report_outputs_can_be_retried_without_following_symlinks(self):
        self.staging()
        sentinel = self.package / 'unrelated.txt'
        sentinel.write_text('unchanged')
        (self.package / '.report.json.pending').symlink_to(sentinel)
        (self.package / '.issue.zip.pending').write_bytes(b'incomplete zip')
        code, _, _ = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(sentinel.read_text(), 'unchanged')
        with zipfile.ZipFile(self.package / 'issue.zip') as archive:
            self.assertIn('report.json', archive.namelist())
        self.assertFalse((self.package / '.report.json.pending').exists())
        self.assertFalse((self.package / '.issue.zip.pending').exists())
        self.assertTrue((self.state / 'restoration-verified').exists())

    def test_owned_unconsumed_request_routes_normal_boot_before_restoring(self):
        self.staging()
        (self.state / 'trial-requested').write_text('1')
        engine = self.engine
        observed = dict(self.environment, **engine.UPDATES)
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(engine, 'original_stock', return_value=(self.original, self.original)))
            stack.enter_context(mock.patch.object(engine, 'environment', side_effect=[observed, dict(observed, boot_fastboot='run boot_normal')]))
            sets = stack.enter_context(mock.patch.object(engine, 'set_environment'))
            writes = stack.enter_context(mock.patch.object(engine, 'write_b'))
            stack.enter_context(mock.patch.object(engine, 'FLAG'))
            engine.FLAG.read_text.return_value = '0x5f'
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            self.assertEqual(engine.report(self.package, self.state), 1)
        sets.assert_called_once_with({'boot_fastboot': 'run boot_normal'})
        writes.assert_not_called()
        self.assertTrue((self.state / 'bootB.backup').exists())
        self.assertTrue((self.state / 'cancellation-requested').exists())
        self.assertFalse((self.state / 'restoration-verified').exists())
        code, _, _ = self.report()
        self.assertEqual(code, 1)  # Cancelled is not a compatibility pass.
        result = json.loads((self.package / 'report.json').read_text())
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(result['kernel_checks_status'], 'not run')
        self.assertTrue((self.state / 'restoration-verified').exists())
        self.assertFalse((self.state / 'bootB.backup').exists())

    def test_original_stock_accepts_only_this_runs_unconsumed_request(self):
        self.original.update(root='rootfsA', kernel='fixture-stock')
        (self.state / 'baseline.json').write_text(json.dumps(self.original))
        (self.state / 'trial-requested').write_text('1')
        engine = self.engine
        with mock.patch.object(engine.baseline, 'capture', return_value=self.original), mock.patch.object(engine, 'idle'), mock.patch.object(engine, 'FLAG'):
            engine.FLAG.read_text.return_value = '0x5f'
            self.assertEqual(engine.original_stock(self.state), (self.original, self.original))
            (self.state / 'trial-requested').unlink()
            with self.assertRaises(ValueError):
                engine.original_stock(self.state)
            (self.state / 'trial-requested').write_text('1')
            with mock.patch.object(engine.baseline, 'capture', return_value=dict(self.original, boot_id='another-boot')):
                with self.assertRaises(ValueError):
                    engine.original_stock(self.state)

    def test_corrupted_backup_refuses_all_partition_writes(self):
        self.staging()
        (self.state / 'bootB.backup').write_bytes(b'corrupt')
        engine = self.engine
        with mock.patch.object(engine, 'original_stock', return_value=(self.original, self.original)), mock.patch.object(engine, 'write_b') as write:
            with self.assertRaises(ValueError):
                engine.report(self.package, self.state)
        write.assert_not_called()
