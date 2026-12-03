# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise durable update boot intent using disposable state."""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "platform/update"))
sys.path.insert(0, str(ROOT / "shared"))
from update_boot import JOURNAL, UpdateBoot, locked_state, pair_transaction


class UpdateBootTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.state = Path(temporary.name)
        self.state.chmod(0o700)
        self.backend = {key: Mock() for key in ("arm_one_shot", "restore_one_shot", "verify_devices")}
        self.boot = UpdateBoot(self.state, "fixture template", self.backend)
        self.intent = dict(slot="B", mode="trial", environment_sha256="a" * 64)

    def test_journal_survives_interruption_and_is_consumed_only_after_restore(self):
        def interrupted(slot, mode, template, save_intent):
            save_intent(self.intent)
            self.assertEqual(pair_transaction.load(self.state, JOURNAL), self.intent)
            raise OSError("interrupted after durable intent")

        self.backend["arm_one_shot"].side_effect = interrupted
        with self.assertRaisesRegex(OSError, "interrupted"):
            self.boot.arm("B", "trial")
        with self.assertRaisesRegex(ValueError, "needs reconciliation"):
            self.boot.arm("B", "trial")
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.boot.reconcile("A", "trial")
        self.backend["restore_one_shot"].assert_not_called()

        recovered = UpdateBoot(self.state, "fixture template", self.backend)
        self.backend["restore_one_shot"].side_effect = ValueError("RTC request remains active")
        with self.assertRaisesRegex(ValueError, "remains active"):
            recovered.reconcile("B", "trial")
        self.assertTrue((self.state / JOURNAL).exists())
        self.backend["restore_one_shot"].side_effect = None
        recovered.reconcile("B", "trial")
        self.backend["restore_one_shot"].assert_called_with(self.intent, "fixture template")
        self.assertFalse((self.state / JOURNAL).exists())

    def test_concurrent_arm_is_refused_before_accessing_boot_devices(self):
        with locked_state(self.state), self.assertRaises(BlockingIOError):
            self.boot.arm("B", "trial")
        self.backend["verify_devices"].assert_not_called()

    def test_unqualified_devices_never_arm(self):
        self.backend["verify_devices"].side_effect = ValueError("geometry mismatch")
        with self.assertRaisesRegex(ValueError, "geometry mismatch"):
            self.boot.arm("B", "trial")
        self.backend["arm_one_shot"].assert_not_called()
        self.assertFalse((self.state / JOURNAL).exists())
