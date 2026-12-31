# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise runtime adapters with a disposable update and platform tree."""

import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "platform/update"))
sys.path.insert(0, str(ROOT / "shared"))
from maintenance_runtime import MaintenanceRuntime, pair_transaction


class MaintenanceRuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.update = base / "update"
        self.platform = base / "system/platform"
        for directory in (self.update, self.platform):
            directory.mkdir(mode=0o700, parents=True)
        self.boot = Mock()
        self.boot.backend = {name: Mock() for name in ("verify_devices", "promote")}
        self.runtime = MaintenanceRuntime(Mock(), self.update,
                                          {"slot": "B", "partitions": {}},
                                          verify_kernel=Mock(), report=Mock(), boot=self.boot)

    def test_settings_backup_requires_matching_receipt_and_contents(self):
        backup = self.update / "config-backup.tar"
        backup.write_bytes(b"settings")
        backup.chmod(0o600)
        expected = hashlib.sha256(b"settings").hexdigest()
        pair_transaction.save(self.update, "config-backup.json", {"sha256": expected, "size": 8})
        self.runtime.check_backup(expected)
        backup.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "readback mismatch"):
            self.runtime.check_backup(expected)

    def test_stale_handoff_blocks_preflight_and_wrong_slots_do_not_change_boot(self):
        io = self.runtime.transaction_io(dict)
        io["publish_handoff"]({"target_slot": "B"})
        self.assertEqual(pair_transaction.load(self.platform, "update-handoff.json")["target_slot"], "B")
        with self.assertRaisesRegex(ValueError, "Previous firmware upgrade handoff"):
            io["check_targets"]("B", "A", {})
        with self.assertRaisesRegex(ValueError, "unexpected fallback"):
            io["select_fallback"]("B")
        with self.assertRaisesRegex(ValueError, "unexpected slot"):
            io["arm_trial"]("A")
        self.boot.backend["promote"].assert_not_called()
        self.boot.arm.assert_not_called()
        io["select_fallback"]("A")
        io["arm_trial"]("B")
        self.boot.backend["promote"].assert_called_once_with("A")
        self.boot.arm.assert_called_once_with("B", "trial")

    def test_active_rtc_request_or_replaced_boot_route_blocks_slot_checks(self):
        self.runtime.storage.check_targets = Mock()
        backend = self.boot.backend
        backend["selected"] = Mock(return_value="A")
        backend["STOCK_FASTBOOT"] = "fastboot"
        backend["RTC_FLAG"] = Mock()
        self.boot.template = "reviewed"
        environment = {"boot_fastboot": "fastboot", "setargs_nand": self.boot.template}
        backend["environment"] = Mock(return_value=environment)
        backend["RTC_FLAG"].read_text.return_value = "0x5f"
        with self.assertRaisesRegex(ValueError, "Boot route or RTC request"):
            self.runtime.check_targets("B", "A", {})
        backend["RTC_FLAG"].read_text.return_value = "0x0"
        environment["boot_fastboot"] = "temporary route"
        with self.assertRaisesRegex(ValueError, "Boot route or RTC request"):
            self.runtime.check_targets("B", "A", {})
        environment["boot_fastboot"] = "fastboot"
        self.runtime.check_targets("B", "A", {})
