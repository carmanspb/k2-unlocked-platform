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
        self.backend = Mock()
        patcher = patch.object(shared, 'transaction', self.backend)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_invalid_or_unverified_payload_never_arms(self):
        with self.assertRaisesRegex(ValueError, 'inactive pair'):
            shared.start(self.state, self.guard, {'bootA': {}, 'rootfsA': {}}, 'k2-plus', self.backend.arm)
        self.assertEqual(self.backend.mock_calls, [])
        self.backend.stage.side_effect = OSError('interrupted write')
        with self.assertRaisesRegex(OSError, 'interrupted write'):
            shared.start(self.state, self.guard, self.candidates, 'k2-plus', self.backend.arm)
        self.backend.arm.assert_not_called()

    def test_prepare_stage_and_recheck_precede_arming(self):
        shared.start(self.state, self.guard, self.candidates, 'k2-plus', self.backend.arm)
        self.assertEqual(self.backend.mock_calls, [
            call.prepare(self.state, self.guard),
            call.stage(self.state, self.guard, self.candidates),
            call.guard_context(self.state, self.guard),
            call.save(self.state, 'shared-trial-request.json', {'slot': 'B', 'mode': 'compatibility-k2-plus'}),
            call.arm('B', 'compatibility-k2-plus'),
        ])

    def test_unresolved_boot_request_prevents_restore(self):
        path = self.state / 'shared-trial-request.json'
        path.touch()
        self.backend.load.return_value = {'slot': 'A', 'mode': 'compatibility-k2-pro'}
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
