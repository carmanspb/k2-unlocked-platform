"""Require the standalone launcher to match its generated develop source."""
from pathlib import Path
import unittest


class GeneratedLauncherInventory(unittest.TestCase):
    def test_generated_source_matches(self):
        root = Path(__file__).resolve().parents[2]
        baseline = (root / 'shared/baseline.py').read_text()
        launcher = (root / 'compatibility-check/installer/install.py').read_text()
        self.assertIn(baseline[baseline.index('class Stock:'):baseline.index('    def sha256(self')], launcher)
        self.assertIn(baseline[baseline.index('def support_value('):baseline.index('def wireless_status(')].rstrip(),
                      launcher)
