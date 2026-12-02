"""Exercise shared trial orchestration without opening devices or boot files."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch

RUNTIME = Path(__file__).resolve().parents[1] / 'runtime'
with patch.object(sys, 'path', [str(RUNTIME), *sys.path]):
    spec = importlib.util.spec_from_file_location('shared_transaction', RUNTIME / 'shared_transaction.py')
    shared = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(shared)


class SharedTransaction(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.state = Path(temporary.name)
        self.guard = Mock(return_value={'normal_slot': 'A'})
        self.candidates = {'bootB': {}, 'rootfsB': {}}
        self.release = '6.18.66-k2unlocked-0.1.0'
        self.backend = Mock()
        patcher = patch.object(shared, 'transaction', self.backend)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_invalid_or_unverified_payload_never_arms(self):
        with self.assertRaisesRegex(ValueError, 'inactive pair'):
            shared.start(self.state, self.guard, {'bootA': {}, 'rootfsA': {}}, 'k2-plus', self.release, self.backend.arm)
        self.assertEqual(self.backend.mock_calls, [])
        self.backend.stage.side_effect = OSError('interrupted write')
        with self.assertRaisesRegex(OSError, 'interrupted write'):
            shared.start(self.state, self.guard, self.candidates, 'k2-plus', self.release, self.backend.arm)
        self.backend.arm.assert_not_called()

    def test_prepare_stage_and_recheck_precede_arming(self):
        shared.start(self.state, self.guard, self.candidates, 'k2-plus', self.release, self.backend.arm)
        self.assertEqual(self.backend.mock_calls, [
            call.prepare(self.state, self.guard),
            call.stage(self.state, self.guard, self.candidates),
            call.guard_context(self.state, self.guard),
            call.save(self.state, 'shared-trial-request.json', {'slot': 'B', 'mode': 'compatibility-k2-plus', 'kernel_release': self.release}),
            call.arm('B', 'compatibility-k2-plus'),
        ])

    def test_unresolved_boot_request_prevents_restore(self):
        path = self.state / 'shared-trial-request.json'
        path.touch()
        self.backend.load.return_value = {'slot': 'A', 'mode': 'compatibility-k2-pro', 'kernel_release': self.release}
        self.backend.guard_context.return_value = {'normal_slot': 'B'}
        self.backend.reconcile.side_effect = ValueError('RTC request is still active')
        with self.assertRaisesRegex(ValueError, 'still active'):
            shared.restore(self.state, self.guard, self.backend.reconcile)
        self.backend.restore.assert_not_called()
        self.backend.reconcile.side_effect = None
        shared.restore(self.state, self.guard, self.backend.reconcile)
        self.assertEqual(self.backend.mock_calls[-2:], [
            call.reconcile('A', 'compatibility-k2-pro'), call.restore(self.state, self.guard),
        ])

    def test_report_requires_verified_stock_and_complete_matching_output(self):
        request = {'slot': 'B', 'mode': 'compatibility-k2-plus',
                   'kernel_release': '6.18.66-k2unlocked-0.1.0'}
        output = (b'K2 compatibility check booted\nmodel=k2-plus\n'
                  b'kernel=6.18.66-k2unlocked-0.1.0\nroot=/dev/mmcblk0p7\n'
                  b'Compatibility startup checks completed.\n')
        with self.assertRaisesRegex(ValueError, 'Stock restoration'):
            shared.assess(request, output, stock_restored=False)
        for log, status in ((output, 'passed'), (b'', 'inconclusive'),
                            (output.split(b'Compatibility startup')[0], 'inconclusive'),
                            (output.replace(b'p7', b'p6'), 'failed'),
                            (output + b'root=/dev/mmcblk0p7\n', 'failed'),
                            (output + b'[    1.0] Kernel panic\n', 'failed')):
            with self.subTest(status=status, log=log):
                self.assertEqual(shared.assess(request, log, stock_restored=True)['status'], status)
        with self.assertRaisesRegex(ValueError, 'exceeds its bound'):
            shared.assess(request, bytes(133 * 1024), stock_restored=True)

    def test_persistent_evidence_is_private_bounded_and_link_safe(self):
        self.backend.state_directory.return_value = self.state
        log = self.state / 'shared-trial.log'
        self.assertEqual(shared.read_evidence(self.state), b'')
        log.write_bytes(b'trial evidence')
        log.chmod(0o600)
        self.assertEqual(shared.read_evidence(self.state), b'trial evidence')
        log.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            shared.read_evidence(self.state)
        log.chmod(0o600)
        log.write_bytes(bytes(133 * 1024))
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            shared.read_evidence(self.state)
        log.rename(self.state / 'other')
        log.symlink_to('other')
        with self.assertRaises(OSError):
            shared.read_evidence(self.state)

    def test_report_waits_for_full_stock_verification_and_can_retry(self):
        (self.state / 'pair-stage-intent.json').touch()
        self.backend.state_directory.return_value = self.state
        self.backend.load.side_effect = [
            FileNotFoundError, FileNotFoundError, {'slot': 'B', 'mode': 'compatibility-k2-plus', 'kernel_release': self.release},
        ]
        verification = Mock(side_effect=[False, True])
        with patch.object(shared, 'restore') as recover, patch.object(shared, 'read_evidence', return_value=b''):
            with self.assertRaisesRegex(ValueError, 'recovery state has been retained'):
                shared.report(self.state, self.guard, self.backend.reconcile, verification)
            self.backend.save.assert_not_called()
            recorded = shared.report(self.state, self.guard, self.backend.reconcile, verification,
                                     manual_recovery=True)
            self.assertEqual(recover.call_count, 2)
        self.assertEqual(recorded, {'status': 'inconclusive', 'reason': 'missing-trial-evidence',
                                    'stock_restored': True, 'manual_recovery': True})
        self.backend.save.assert_called_once_with(self.state, 'shared-trial-result.json', recorded)

    def test_report_with_no_staging_does_not_restore_a_slot(self):
        self.backend.state_directory.return_value = self.state
        self.backend.load.side_effect = FileNotFoundError
        with patch.object(shared, 'restore') as recover:
            recorded = shared.report(self.state, self.guard, self.backend.reconcile, lambda: True)
        recover.assert_not_called()
        self.assertEqual(recorded['reason'], 'trial-not-requested')

    def test_only_verified_restored_backup_files_are_removed(self):
        for name in ('pair-stage-intent.json', 'pair-restore-verified.json'):
            (self.state / name).touch()
        backup = self.state / 'pair-backup'
        backup.mkdir(mode=0o700)
        boot = backup / 'bootB.backup'
        boot.touch(mode=0o600)
        unknown = backup / 'other'
        unknown.touch(mode=0o600)
        self.backend.state_directory.side_effect = lambda path: path
        self.backend.load.return_value = {'stock_restored': True}
        self.backend.guard_context.return_value = {'normal_slot': 'A'}
        with self.assertRaisesRegex(ValueError, 'Unknown or unsafe'):
            shared.discard_restored_backups(self.state, self.guard)
        self.assertTrue(boot.exists())
        unknown.unlink()
        shared.discard_restored_backups(self.state, self.guard)
        shared.discard_restored_backups(self.state, self.guard)
        self.assertFalse(backup.exists())
        self.backend.guard_context.assert_called_with(self.state, self.guard, all_payloads=True)
