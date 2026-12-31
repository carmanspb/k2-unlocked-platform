# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Verify bounded report contents and the private UDISK paths."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "platform/update"))
sys.path.insert(0, str(ROOT / "shared"))
from update_report import failure_report


class FailureReports(unittest.TestCase):
    def test_report_contains_allowlisted_fields_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary)
            state.chmod(0o700)
            attempt = "a" * 64
            (state / "config-backup.tar").write_text("private-config-fixture")
            report = failure_report(state, attempt, "1.2.0", "1.4.0",
                                    "write-rootfs", True, "A", {"rootfs-readback": "failed"})
            self.assertEqual(report, state / "reports" / attempt)
            self.assertTrue((report / "README.txt").read_text().startswith("K2 Unlocked firmware upgrade report\n"))
            self.assertIn("attach update-report.zip", (report / "README.txt").read_text())
            archive = report / "update-report.zip"
            self.assertEqual(archive.stat().st_mode & 0o777, 0o600)
            with ZipFile(archive) as bundle:
                self.assertEqual(bundle.namelist(), ["summary.json"])
                text = bundle.read("summary.json")
                self.assertNotIn(b"private-config-fixture", text)
                self.assertEqual(json.loads(text)["next_boot_slot"], "A")
            with self.assertRaises(ValueError):
                failure_report(state, "../unsafe", "1.0.0", "1.4.0", "preflight", False, None)
