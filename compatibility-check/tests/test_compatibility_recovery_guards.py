# SPDX-License-Identifier: GPL-3.0-only
"""Regression tests for stock-only restoration and interrupted backup cleanup."""
import contextlib
import io
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock
import sys

ROOT = Path(__file__).resolve().parents[2]
with mock.patch.object(sys, 'path', [str(ROOT / 'compatibility-check/runtime'), str(ROOT / 'shared'), *sys.path]):
    import shared_transaction as tx
    import shared_workflow as workflow
    import stock_helpers as stock


class RecoveryReadiness(unittest.TestCase):
    def test_final_report_storage_uses_saved_geometry_and_preserves_initial_assessment(self):
        backend = workflow
        base = backend.baseline
        result = {'status': 'inconclusive', 'reason': 'missing-trial-evidence'}
        original = {'stock': {'partitions': {'mmcblk0p14': {
            'partition': '14', 'label': 'UDISK', 'start': '1500000', 'size': '50000000',
            'dev': '179:14', 'ro': '0', 'PARTUUID': 'secret'}}},
            'hardware': {'details': {'eMMC sectors': '61071360',
                                     'eMMC logical block size (bytes)': '4096',
                                     'eMMC sector unit': '512 bytes (Linux sysfs)'}}}
        initial = {'model': 'F021', base.PARTITION_REPORT_STATUS: 'unknown'}
        with mock.patch.object(base, 'partition_inventory', side_effect=AssertionError('no rescan')):
            backend.add_saved_hardware(result, original, initial)
            lines = []
            backend.show_report(result, output=lines.append)
        self.assertIn('  eMMC partition p14: number 14, label UDISK, start 1500000, sectors 50000000', lines)
        self.assertIn('  eMMC logical block size (bytes): 4096', lines)
        self.assertNotIn('PARTUUID', str(result))
        self.assertNotIn('secret', str(result))
        # An older trial may have missed the initial snapshot entirely.
        result = {'status': 'inconclusive', 'reason': 'missing-trial-evidence'}
        backend.add_saved_hardware(result, original, {})
        lines = backend.legacy_assessment(result)
        self.assertIn('Stock eMMC partition p14: number 14, label UDISK, start 1500000, sectors 50000000', lines)
        self.assertNotIn('secret', str(result))

    def test_preflight_and_recovery_storage_guards_do_not_require_printer_services(self):
        with tempfile.TemporaryDirectory() as root:
            package = Path(root)
            state = package / 'state'
            state.mkdir(mode=0o700)
            layout = {'normal_slot': 'A', 'layout_sha256': 'a' * 64, 'serial_number': '0123456789ABCD'}
            hashes = {name: 'b' * 64 for name in tx.storage.PAYLOADS}
            for model in ('k2-plus', 'k2-pro', 'k2'):
                with self.subTest(model=model):
                    stable = {'model': model, 'compatible': ['fixture'], 'kernel': 'stock', 'partitions': {}}
                    original = dict(layout, stock=dict(stable, tree_fingerprint='tree', active_boot_sha256=hashes['bootA']),
                                    environment_sha256='stock environment')
                    current = dict(stable, errors=[], root='/dev/mmcblk0p6', serial_number=layout['serial_number'],
                                   boot_settings={'boot_partition': 'bootA', 'root_partition': 'rootfsA'})
                    with mock.patch.object(workflow.transaction, 'load', return_value=original),                             mock.patch.object(workflow.baseline, 'capture', return_value=current),                             mock.patch.object(workflow, 'check_stock_storage'),                             mock.patch.object(workflow.stock_workflow, 'read_json', return_value={}),                             mock.patch.object(workflow.kernel_test, 'shared_preflight', return_value=model),                             mock.patch.object(workflow.storage, 'block_usage', return_value=({'179:6'}, set())),                             mock.patch.object(workflow.storage, 'qualify_layout', return_value=layout),                             mock.patch.object(Path, 'read_bytes', return_value=b'fixture'),                             mock.patch.object(workflow.baseline, 'tree_fingerprint', return_value='tree'),                             mock.patch.object(workflow.transaction, 'inventory_hashes', return_value=hashes),                             mock.patch.object(stock, 'query_status', side_effect=OSError('Moonraker unavailable')) as query:
                        # Both start and report use the same strict storage guard.
                        self.assertEqual(workflow.guard(package, state, model), dict(layout, payload_sha256=hashes))
                        boot = {'RTC_FLAG': mock.Mock(), 'environment': mock.Mock(return_value={}),
                                'environment_digest': mock.Mock(return_value='stock environment')}
                        boot['RTC_FLAG'].read_text.return_value = '0x0'
                        _, check, check_layout, verify = workflow.recovery_callbacks(
                            package, state, model, boot, 'config', original, 'template')
                        self.assertEqual(check(), dict(layout, payload_sha256=hashes))
                        self.assertEqual(check_layout(), layout)
                        self.assertTrue(verify())
                        boot['environment_digest'].return_value = 'unexpected environment'
                        self.assertFalse(verify())
                        query.assert_not_called()

    def test_final_arming_checks_storage_and_boot_settings_not_application_status(self):
        for model in ('k2-plus', 'k2-pro', 'k2'):
            with self.subTest(model=model), tempfile.TemporaryDirectory() as root:
                state = Path(root)
                boot = {'arm_one_shot': mock.Mock()}
                candidates = {'bootB': {'sha256': 'a' * 64}, 'rootfsB': {'sha256': 'b' * 64}}
                check = mock.Mock()
                with mock.patch.object(workflow, 'check_logging_parent'),                         mock.patch.object(workflow.root_slot_evidence, 'reserve') as reserve,                         mock.patch.object(stock, 'query_status', side_effect=OSError('Moonraker unavailable')) as query:
                    workflow.arm_trial(state, state, {'normal_slot': 'A'}, candidates, boot, 'config', 'template',
                                       time.monotonic(), {}, mock.Mock(), check, 'B', 'compatibility-' + model)
                check.assert_called_once_with()
                reserve.assert_called_once_with(state, 'A', candidates['rootfsB'])
                boot['arm_one_shot'].assert_called_once()
                query.assert_not_called()


class InterruptedBackup(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.package = Path(temporary.name)
        self.state = self.package / 'state'
        self.state.mkdir(mode=0o700)
        self.backup = self.state / 'pair-backup'
        self.backup.mkdir(mode=0o700)
        self.partial = self.backup / 'bootB.backup'
        self.partial.write_bytes(b'partial read')
        self.partial.chmod(0o600)
        self.layout = dict(normal_slot='A', serial_number='0123456789ABCD', layout_sha256='a' * 64)
        self.sample = dict(self.layout, payload_sha256={name: 'b' * 64 for name in tx.storage.PAYLOADS})
        self.guard = mock.Mock(return_value=self.sample)
        self.verify = mock.Mock(return_value=True)

    def test_full_report_cleans_partial_backup_without_device_writes(self):
        original = {'normal_slot': 'A', 'serial_number': self.layout['serial_number'], 'environment_sha256': 'stock'}
        tx.transaction.save(self.state, 'shared-stock.json', original)
        for name in ('pair-context.json', 'pair-stage-intent.json'):
            pending = self.state / ('.kernel-test-' + name + '.pending')
            pending.write_bytes(b'partial journal')
            pending.chmod(0o600)
        boot = {'verify_devices': mock.Mock(), 'RTC_FLAG': mock.Mock(), 'environment': mock.Mock(return_value={}),
                'environment_digest': mock.Mock(return_value='stock'), 'restore_one_shot': mock.Mock()}
        boot['RTC_FLAG'].read_text.return_value = '0x0'
        release = {'kernel': {'release': '6.18.66-k2unlocked-1.0.1'}}
        def guard(package, state, model, *, inventory=True):
            return self.sample if inventory else self.layout
        with mock.patch.object(workflow, 'inputs', return_value=(release, 'k2-plus', 'template')), \
                mock.patch.object(workflow.runpy, 'run_path', return_value=boot), \
                mock.patch.object(workflow, 'guard', side_effect=guard), \
                mock.patch.object(tx.transaction, 'write_payload') as write, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(workflow.report(self.package, self.state), 1)
        write.assert_not_called()
        boot['restore_one_shot'].assert_not_called()
        self.assertFalse(self.state.exists())
        self.assertEqual(len(list(self.package.glob('results/*.zip'))), 1)

    def test_partial_backup_is_preserved_until_original_state_verifies(self):
        tx.transaction.save(self.state, 'shared-trial-result.json', {'stock_restored': True})
        self.verify.return_value = False
        with self.assertRaisesRegex(ValueError, 'Original stock boot settings'):
            tx.discard_restored_backups(self.state, self.guard, verify_stock=self.verify)
        self.assertTrue(self.partial.exists())
        self.verify.return_value = True
        unknown = self.backup / 'unrelated'
        unknown.touch(mode=0o600)
        with self.assertRaisesRegex(ValueError, 'Unknown or unsafe'):
            tx.discard_restored_backups(self.state, self.guard, verify_stock=self.verify)
        self.assertTrue(self.partial.exists())
        self.assertTrue(unknown.exists())

    def test_later_write_marker_without_stage_intent_blocks_report(self):
        tx.transaction.save(self.state, 'pair-write-bootB.json', {'started': True})
        with self.assertRaisesRegex(ValueError, 'without its stage intent'):
            tx.report(self.state, self.guard, mock.Mock(), self.verify)
        self.assertTrue(self.partial.exists())
        self.assertFalse((self.state / 'shared-trial-result.json').exists())

    def test_backups_remain_if_staging_started_without_verified_restoration(self):
        tx.transaction.save(self.state, 'shared-trial-result.json', {'stock_restored': True})
        tx.transaction.save(self.state, 'pair-stage-intent.json', {'bootB': {}})
        with self.assertRaisesRegex(ValueError, 'Verified restoration'):
            tx.discard_restored_backups(self.state, self.guard, verify_stock=self.verify)
        self.assertTrue(self.partial.exists())
