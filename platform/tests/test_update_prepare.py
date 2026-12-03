# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Verify the approved update handoff on disposable UDISK trees."""

import hashlib
import json
from pathlib import Path
import runpy
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "platform/update"))
sys.path.insert(0, str(ROOT / "shared"))
from update_boot import UpdateBoot
from update_prepare import pair_transaction, prepare, recover_unentered, retire_confirmed


class UpdatePreparation(unittest.TestCase):
    def test_backup_strips_the_bridge_key_without_editing_live_settings(self):
        bridge = self.config / "creality-bridge.json"
        original = '{"cloud":{"registration_key":"one-time-secret","region":"global"}}'
        bridge.write_text(original)
        self.prepare()
        with tarfile.open(self.update / "config-backup.tar") as archive:
            copied = archive.extractfile("config/creality-bridge.json").read()
            self.assertEqual(json.loads(copied), {"cloud": {"region": "global"}})
        self.assertNotIn(b"one-time-secret", (self.update / "config-backup.tar").read_bytes())
        self.assertEqual(bridge.read_text(), original)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.update = root / "update"
        self.update.mkdir(mode=0o700)
        self.config = root / "config"
        (self.config / "backups").mkdir(parents=True)
        (self.config / "printer.cfg").write_text("settings")
        (self.config / "backups/old.tar").write_text("old backup")
        self.manifest = b"fixture"
        self.digest = hashlib.sha256(self.manifest).hexdigest()
        parent = self.update / "pending"
        parent.mkdir(mode=0o700)
        (parent / self.digest).mkdir(mode=0o700)
        self.verifier = {"bounded": Mock(return_value=self.manifest), "MAX_MANIFEST": 100,
                         "verify": Mock(return_value={"version": "1.1.0"}), "verify_upgrade": Mock()}
        self.installed = dict(version="1.0.0", target={}, kernel={}, slot="B", partitions={})
        self.idle, self.quiesce, self.restore, self.arm = Mock(return_value=True), Mock(), Mock(), Mock()

    def prepare(self):
        prepare(self.update, self.config, self.digest, Path("trust.pem"), self.verifier, self.installed,
                idle=self.idle, quiesce=self.quiesce, restore=self.restore, arm=self.arm)

    def test_unarmed_failure_cleans_up_and_restores_applications(self):
        self.arm.side_effect = ValueError("boot state changed before arming")
        with self.assertRaisesRegex(ValueError, "boot state changed"):
            self.prepare()
        self.restore.assert_called_once()
        self.assertEqual({entry.name for entry in self.update.iterdir()}, {"pending"})
        self.arm.side_effect = None
        self.prepare()

    def test_interrupted_arming_keeps_recovery_records_and_services_stopped(self):
        def interrupted(state, _slot):
            pair_transaction.save(state, "boot-request.json", {"fixture": True})
            raise OSError("RTC write interrupted")

        self.arm.side_effect = interrupted
        with self.assertRaisesRegex(OSError, "RTC write interrupted"):
            self.prepare()
        self.restore.assert_not_called()
        self.assertTrue((self.update / "request.json").is_file())
        self.assertTrue((self.update / "config-backup.tar").is_file())

    def test_restart_restores_only_owned_environment_and_releases_preparation(self):
        backend = runpy.run_path(str(ROOT / "platform/services/platform/boot-selection"))
        backend["verify_devices"] = Mock()
        template = "setenv bootargs root=${nand_root} ro"
        values = dict(bootcmd=backend["BOOT_COMMAND"], boot_normal=backend["NORMAL_ROUTE"],
                      boot_partition="bootB", root_partition="rootfsB", boot_fastboot="fastboot",
                      setargs_nand=template, protected="keep")
        original = values.copy()

        def command(args):
            if args[0] == backend["FW_PRINTENV"]:
                return "\n".join(f"{key}={value}" for key, value in values.items())
            values.update(line.split(" ", 1) for line in Path(args[-1]).read_text().splitlines())

        def environment():
            return dict(values)

        backend["environment"] = environment
        flag = Mock()
        flag.read_text.return_value = "0x0"
        flag.write_text.side_effect = OSError("power interrupted before RTC write")
        boot = UpdateBoot(self.update, template, backend, command=command, flag=flag, runtime=self.update)
        self.arm.side_effect = lambda state, slot: boot.arm_locked(state, slot, "maintenance")
        with self.assertRaisesRegex(OSError, "power interrupted"):
            self.prepare()
        self.assertNotEqual(values["boot_fastboot"], "fastboot")
        platform = self.update.parent / "platform"
        platform.mkdir()
        with self.assertRaisesRegex(ValueError, "does not belong"):
            recover_unentered(self.update, platform, ("B", "0.9.0"), boot)
        self.assertTrue(recover_unentered(self.update, platform, ("B", "1.0.0"), boot))
        self.assertEqual(values, original)
        self.assertEqual({entry.name for entry in self.update.iterdir()}, {"pending", "reports"})
        from zipfile import ZipFile
        reports = list((self.update / "reports").glob("*/update-report.zip"))
        self.assertEqual(len(reports), 1)
        with ZipFile(reports[0]) as bundle:
            summary = json.loads(bundle.read("summary.json"))
            self.assertEqual(summary["checks"], {"maintenance-entry": "unknown"})
            self.assertEqual(summary["next_boot_slot"], "B")
            self.assertFalse(summary["writes_began"])
        self.assertFalse(recover_unentered(self.update, platform, ("B", "1.0.0"), boot))
        self.arm.side_effect = None
        self.prepare()

    def test_unknown_printer_state_leaves_preparation_untouched(self):
        self.idle.return_value = None
        with self.assertRaisesRegex(ValueError, "busy or its state is unknown"):
            self.prepare()
        self.quiesce.assert_not_called()
        self.arm.assert_not_called()
        self.assertEqual([entry.name for entry in self.update.iterdir()], ["pending"])

    def test_confirmation_preserves_backup_and_allows_the_next_preparation(self):
        self.prepare()
        backups = self.config / "backups"
        destination = backups / f"firmware-{self.digest}.tar"
        with self.assertRaisesRegex(ValueError, "does not match"):
            retire_confirmed(self.update, backups, self.digest, "1.1.0", "A")
        self.assertFalse(destination.exists())
        expected = (self.update / "config-backup.tar").read_bytes()
        retire_confirmed(self.update, backups, self.digest, "1.1.0", "B")
        retire_confirmed(self.update, backups, self.digest, "1.1.0", "B")
        self.assertEqual(destination.read_bytes(), expected)
        self.assertEqual(destination.stat().st_nlink, 1)
        self.assertEqual({entry.name for entry in self.update.iterdir()}, {"pending"})
        self.prepare()

    def test_durable_handoff_and_config_backup_exist_before_arming(self):
        def check(state, slot):
            self.quiesce.assert_called_once()
            self.assertEqual(slot, "B")
            request = pair_transaction.load(state, "request.json")
            self.assertEqual(request["manifest_sha256"], self.digest)
            self.assertEqual(pair_transaction.load(state, "installed.json")["manifest_sha256"], self.digest)
            archive = state / "config-backup.tar"
            self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), request["backup_sha256"])
            self.assertEqual(archive.stat().st_nlink, 1)
            with tarfile.open(archive) as bundle:
                self.assertEqual(bundle.getnames(), ["config", "config/printer.cfg"])

        self.arm.side_effect = check
        self.prepare()
        self.arm.assert_called_once()
        with self.assertRaisesRegex(ValueError, "Previous update"):
            self.prepare()
