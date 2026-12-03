# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise the promotion journal against a disposable boot-control model."""

import sys
import runpy
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "platform/services/platform"))
from trial_confirmation import ConfirmationIO, Trial, confirm


class TrialConfirmation(unittest.TestCase):
    def test_openrc_start_records_are_sufficient_without_a_klipper_api(self):
        module = runpy.run_path(str(Path(__file__).resolve().parents[2] / "platform/services/platform/boot-confirm"))
        health = module["health"]
        provision = {"regular": Mock(return_value=b"1.3.0\n")}
        readiness = Path("fixture")
        provision["regular"].side_effect = lambda path, **_: (
            b"k2-klipper\nk2-moonraker\n" if path == readiness else b"1.3.0\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            started = Path(directory)
            with patch.dict(health.__globals__, {"provision": provision, "OPENRC_STARTED": started}):
                for name in ("k2-ssh", "k2-klipper", "k2-moonraker"):
                    (started / name).touch()
                self.assertIsNone(health(self.trial, readiness))
                (started / "k2-klipper").unlink()
                self.assertEqual(health(self.trial, readiness), "k2-klipper-not-ready")

    def test_trial_journal_is_reconciled_only_by_the_matching_boot(self):
        module = runpy.run_path(str(Path(__file__).resolve().parents[2] / "platform/services/platform/boot-confirm"))
        reconcile = module["reconcile_trial"]
        factory = Mock()
        backend = SimpleNamespace(UpdateBoot=factory, boot_template=lambda: "reviewed")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            update = root / "update"
            update.mkdir()
            (update / "boot-request.json").touch()
            platform = root / "system/platform"
            with patch.dict(sys.modules, {"update_boot": backend}), \
                 patch.dict(reconcile.__globals__, {"running_identity": lambda: ("A", *self.running[1:])}):
                reconcile(platform, self.trial)
            factory.assert_not_called()
            with patch.dict(sys.modules, {"update_boot": backend}), \
                 patch.dict(reconcile.__globals__, {"running_identity": lambda: self.running}):
                reconcile(platform, self.trial)
            factory.assert_called_once_with(update, "reviewed")
            factory.return_value.reconcile.assert_called_once_with("B", "trial")

    def setUp(self):
        self.trial = Trial("a" * 64, "B", "A", "1.3.0", "6.18.66-k2")
        self.running = ("B", "1.3.0", "6.18.66-k2")
        self.current = "A"
        self.reason = None
        self.events = []

    def io(self, setter=None):
        def set_default(slot):
            self.events.append(("switch", slot))
            self.current = slot

        return ConfirmationIO(
            running_identity=lambda: self.running,
            default_slot=lambda: self.current,
            check_health=lambda: self.reason,
            set_default=setter or set_default,
            persist=lambda phase, reason: self.events.append(("persist", phase, reason)),
            publish=lambda phase, reason: self.events.append(("publish", phase, reason)),
            disable=lambda: self.events.append(("disable",)),
        )

    def test_health_then_durable_intent_then_switch_and_confirmation(self):
        self.assertEqual(confirm(self.trial, "trial-armed", self.io()), "confirmed")
        self.assertEqual(self.current, "B")
        self.assertLess(self.events.index(("persist", "promoting", None)),
                        self.events.index(("switch", "B")))
        self.assertEqual(self.events[-1], ("disable",))

    def test_failed_health_leaves_default_and_no_automatic_retry(self):
        self.reason = "klipper-not-ready"
        self.assertEqual(confirm(self.trial, "trial-armed", self.io()), "failed")
        self.assertEqual(self.current, "A")
        self.assertIn(("persist", "failed", self.reason), self.events)
        self.events.clear()
        self.assertEqual(confirm(self.trial, "failed", self.io()), "failed")
        self.assertFalse(self.events)

    def test_fallback_boot_cannot_promote(self):
        self.running = ("A", "1.2.0", "6.18.66-k2")
        self.assertEqual(confirm(self.trial, "trial-armed", self.io()), "unmatched")
        self.assertFalse(self.events)

    def test_write_error_after_success_is_resolved_by_readback(self):
        def set_then_error(slot):
            self.current = slot
            raise OSError("simulated lost acknowledgement")

        self.assertEqual(confirm(self.trial, "trial-armed", self.io(set_then_error)), "confirmed")

    def test_promotion_recovers_after_interrupted_receipt(self):
        self.current = "B"
        self.assertEqual(confirm(self.trial, "promoting", self.io()), "confirmed")
        self.assertNotIn(("switch", "B"), self.events)

    def test_unverified_default_keeps_intent(self):
        def corrupt_selection(_):
            self.current = None

        self.assertEqual(confirm(self.trial, "trial-armed", self.io(corrupt_selection)), "promoting")
        self.assertEqual(self.events[-1], ("publish", "promoting", "default-unverified"))


class OpenRCConfirmation(unittest.TestCase):
    def test_failed_service_is_named_on_screen_and_in_report(self):
        import json
        import os

        run = runpy.run_path(str(Path(__file__).resolve().parents[2] / "platform/services/platform/boot-confirm"))["run"]
        provision = run.__globals__["provision"]
        report = Mock(return_value=Path("/mnt/UDISK/report"))
        promote = Mock()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            platform = root / "system/platform"
            platform.mkdir(parents=True)
            handoff = platform / "update-handoff.json"
            handoff.write_text(json.dumps({
                "schema": 1, "phase": "trial-armed", "manifest_sha256": "a" * 64,
                "from_version": "1.2.0", "version": "1.3.0", "target_slot": "B",
                "kernel_release": "6.18.66-k2",
            }))
            handoff.chmod(0o600)
            with patch.dict(provision["regular"].__globals__, ROOT_UID=os.getuid(), ROOT_GID=os.getgid()), \
                 patch.dict(sys.modules, {"update_report": SimpleNamespace(failure_report=report)}), \
                 patch.dict(run.__globals__, {
                     "running_identity": lambda: ("B", "1.3.0", "6.18.66-k2"),
                     "default_slot": lambda: "A", "select_default": promote,
                     "health": lambda *_: "k2-camera-not-ready", "trial_argument": lambda: True,
                 }):
                self.assertEqual(run(platform, root / "status", root / "services"), "failed")
            status = json.loads((root / "status/installation.json").read_text())
            self.assertIn("k2-camera", status["message"])
            self.assertTrue(status["fallback_verified"])
            self.assertEqual(status["report_path"], "/mnt/UDISK/report")
        promote.assert_not_called()
        self.assertEqual(report.call_args.args[-1],
                         {"boot-confirmation": "failed", "k2-camera-not-ready": "failed"})

    def test_first_install_and_update_record_status_before_disabling_service(self):
        import json
        import os
        import runpy
        import tempfile
        from unittest.mock import patch

        module = runpy.run_path(str(Path(__file__).resolve().parents[2] / "platform/services/platform/boot-confirm"))
        run = module["run"]
        for previous in (None, "1.2.0"):
            with self.subTest(previous=previous), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                platform = root / "platform"
                platform.mkdir()
                runtime = root / "status"
                selection = ["A"]
                calls = []
                handoff = {
                    "schema": 1, "phase": "trial-armed", "manifest_sha256": "a" * 64,
                    "from_version": previous, "version": "1.3.0", "target_slot": "B",
                    "kernel_release": "6.18.66-k2",
                }
                (platform / "update-handoff.json").write_text(json.dumps(handoff))

                def promote(slot):
                    state = json.loads((platform / "boot-confirmation.json").read_text())
                    self.assertEqual(state["phase"], "promoting")
                    selection[0] = slot

                def command(args):
                    status = json.loads((runtime / "installation.json").read_text())
                    self.assertEqual(status["state"], "confirmed")
                    self.assertEqual(status["attempt_id"], "a" * 64)
                    self.assertEqual(status["kind"], "install" if previous is None else "update")
                    calls.append(tuple(args))

                original = module["provision"]
                retirement = Mock()
                with patch.dict(original["regular"].__globals__, ROOT_UID=os.getuid(), ROOT_GID=os.getgid()):
                    (platform / "update-handoff.json").chmod(0o600)
                    with patch.dict(sys.modules, {"update_prepare": SimpleNamespace(retire_confirmed=retirement)}), \
                         patch.dict(run.__globals__, {
                        "running_identity": lambda: ("B", "1.3.0", "6.18.66-k2"),
                        "default_slot": lambda: selection[0], "select_default": promote,
                        "health": lambda *_: None, "command": command, "trial_argument": lambda: True,
                    }):
                        with patch.dict(run.__globals__, {"trial_argument": lambda: False}):
                            with self.assertRaisesRegex(ValueError, "lacks the one-time trial"):
                                run(platform, runtime, root / "services")
                        self.assertEqual(selection[0], "A")
                        self.assertEqual(run(platform, runtime, root / "services"), "confirmed")
                self.assertEqual(selection[0], "B")
                self.assertFalse((platform / "update-handoff.json").exists())
                self.assertEqual(retirement.call_count, int(previous is not None))
                self.assertEqual(calls, [("/sbin/rc-update", "del", "k2-boot-confirm", "default")])
