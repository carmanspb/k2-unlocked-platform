"""Verify synthetic USB capture verdicts independently from the emulator."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / '.github/scripts/scribbler/matrix.py'
SPEC = importlib.util.spec_from_file_location('scribbler_matrix', SCRIPT)
matrix = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(matrix)

CHAMBER = """ehci-platform 4101000.usb: new USB bus registered, assigned bus number 3
uvcvideo 3-1:1.0: Found UVC 1.10
H264 1920x1080 1/15
usb 3-1: K2 chamber bulk capture: IRQ every 5 buffers, 8 ms scan
PROBE frames=60 errors=0
"""
SECONDARY = """ehci-platform 4200000.usb: new USB bus registered, assigned bus number 1
uvcvideo 1-1:1.0: Found UVC 1.10
H264 1280x720 1/15
PROBE frames=60 errors=0
"""


class ScribblerTests(unittest.TestCase):
    PRO = ("panel",)

    def test_batching_follows_controller_not_bus_number(self):
        self.assertEqual(matrix.stream_errors(CHAMBER, 'chamber', 'bulk', False), [])
        self.assertEqual(matrix.stream_errors(SECONDARY, 'secondary', 'iso', True), [])
        self.assertIn('wrong UVC controller', matrix.stream_errors(
            CHAMBER.replace('3-1:', '1-1:'), 'chamber', 'bulk', False))
        self.assertIn('missing chamber batching', matrix.stream_errors(
            CHAMBER, 'chamber', 'iso', False))
        self.assertIn('batching on secondary controller', matrix.stream_errors(
            SECONDARY + 'K2 chamber capture: 64 packets per URB', 'secondary', 'iso', True))

    def test_missing_evidence_and_kernel_faults_fail(self):
        for log in (CHAMBER.replace('60', '59'), CHAMBER.replace('H264', 'MJPEG'),
                    CHAMBER.replace('1920', '1280'), CHAMBER + 'Kernel panic'):
            with self.subTest(log=log):
                self.assertTrue(matrix.stream_errors(log, 'chamber', 'bulk', False))

    def test_only_first_frame_can_trigger_retry(self):
        log = SECONDARY.replace('errors=0', 'errors=1') + 'flag frame=0 bytes=4 flags=12041'
        self.assertEqual(matrix.stream_errors(log, 'secondary', 'iso', True), [matrix.STARTUP])
        later = log.replace('frame=0', 'frame=1')
        self.assertEqual(matrix.stream_errors(later, 'secondary', 'iso', True),
                         ['incomplete or corrupt capture'])

    def test_retry_keeps_first_result_visible(self):
        for second, status in [([], 'WARN'), ([matrix.STARTUP], 'FAIL')]:
            with patch.object(matrix, 'trial', side_effect=[[matrix.STARTUP], second]) as trial:
                row = matrix.run_case(self, 'panel', 'iso', 'secondary')
            self.assertEqual(row['status'], status)
            self.assertNotEqual(trial.call_args_list[0].args[-1], trial.call_args_list[1].args[-1])
            self.assertIn(f'{status} panel', matrix.report([row], 'abc'))

    def test_isolation_failure_cannot_be_retried_away(self):
        with patch.object(matrix, 'trial', return_value=[matrix.STARTUP, 'wrong UVC controller']) as trial:
            row = matrix.run_case(self, 'panel', 'iso', 'secondary')
        self.assertEqual(row['status'], 'FAIL')
        trial.assert_called_once()
