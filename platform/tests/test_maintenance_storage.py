# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""RAM maintenance block guards with disposable system inventory fixtures."""

from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "platform/update"))
sys.path.insert(0, str(ROOT / "shared"))
from maintenance_storage import MaintenanceStorage, pair_storage, pair_transaction


class MaintenanceStorageTests(unittest.TestCase):
    def setUp(self):
        self.entries = {}
        self.reads = {
            "/proc/cmdline": "root=/dev/mmcblk0p7 k2_maintenance=1",
            "/proc/self/mountinfo": "1 0 0:1 / / rw - rootfs rootfs rw\n",
            "/proc/swaps": "Filename Type Size Used Priority\n",
        }
        start = 2048
        for label, (minor, size) in pair_storage.PAYLOADS.items():
            name = f"mmcblk0p{minor}"
            fields = {"dev": f"179:{minor}", "partition": str(minor), "ro": "0",
                      "size": str(size // 512), "start": str(start)}
            for field, value in fields.items():
                self.reads[f"/sys/class/block/{name}/{field}"] = value
            self.reads[f"/sys/class/block/{name}/uevent"] = f"PARTNAME={label}\n"
            self.entries[name] = dict(fields, label=label)
            start += size // 512
        self.holders = []
        system = mock.Mock()
        system.read.side_effect = lambda path, limit=4096: self.reads[path]
        system.paths.side_effect = lambda pattern: {
            "/sys/class/block/mmcblk0p*": [Path("/sys/class/block", name) for name in self.entries],
            "/sys/class/block/mmcblk0/holders/*": [],
            "/sys/class/block/mmcblk0p*/holders/*": self.holders,
        }[pattern]
        self.fallback = "A"
        self.storage = MaintenanceStorage(system, self.entries, "B", lambda: self.fallback)

    def test_rechecks_ram_and_targets_before_opening_any_write(self):
        payload = {"size": 16, "sha256": "a" * 64}
        with mock.patch.object(pair_transaction, "write_payload") as writer:
            self.storage.check_targets("B", "A", {"boot.img": payload, "rootfs.ext4": payload})
            self.storage.write_and_verify("B", "boot.img", Path("/fixture/boot.img"), payload)
            writer.assert_called_once_with("bootB", "A", Path("/fixture/boot.img"), 16, "a" * 64)
            writer.reset_mock()
            self.holders.append(Path("/sys/class/block/mmcblk0p7/holders/dm-1"))
            with self.assertRaisesRegex(ValueError, "mounted or held"):
                self.storage.write_and_verify("B", "boot.img", Path("/fixture/boot.img"), payload)
            writer.assert_not_called()

    def test_refuses_stock_root_wrong_boot_intent_and_geometry_change(self):
        payloads = {"boot.img": {"size": 16}, "rootfs.ext4": {"size": 16}}
        for key, value, error in (
            ("/proc/self/mountinfo", "1 0 179:7 / / rw - ext4 /dev/mmcblk0p7 rw\n", "RAM root"),
            ("/proc/cmdline", "root=/dev/mmcblk0p7", "did not enter maintenance"),
            ("/sys/class/block/mmcblk0p7/start", "42", "partition map changed"),
        ):
            with self.subTest(key=key), mock.patch.dict(self.reads, {key: value}):
                with self.assertRaisesRegex(ValueError, error):
                    self.storage.check_targets("B", "A", payloads)
