# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise the real geometry guard against stock-shaped disposable fixtures."""

from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "platform/update"), str(ROOT / "shared")]
from stock_install_guard import FACTORY_FIELDS, QUALIFIED_TARGET, pair_storage, stock_install_guard


class StockInstallGuard(unittest.TestCase):
    def setUp(self):
        self.partitions = {}
        start = 2048
        for label, (minor, size) in pair_storage.PAYLOADS.items():
            self.partitions[f"mmcblk0p{minor}"] = dict(label=label, dev=f"179:{minor}",
                                                       partition=str(minor), size=str(size // 512),
                                                       start=str(start), ro="0")
            start += size // 512
        self.system = Mock()
        factory = {field: QUALIFIED_TARGET[name] for name, field in FACTORY_FIELDS.items()}
        self.system.command.side_effect = lambda args: f"{args[-1]} = {factory[args[-1]]}"
        self.files = {
            "/proc/cmdline": "root=/dev/mmcblk0p6",
            "/proc/self/mountinfo": "1 0 179:6 / /rom ro - squashfs /dev/mmcblk0p6 ro",
            "/proc/swaps": "Filename Type Size Used Priority",
        }
        self.system.read.side_effect = lambda path, *args: self.files[path]
        self.system.paths.return_value = []
        self.template = "setenv bootargs root=${nand_root} ro"
        self.environment = dict(boot_partition="bootA", root_partition="rootfsA",
                                boot_fastboot="fastboot", setargs_nand=self.template)
        self.boot = {"environment": lambda: self.environment, "selected": lambda _: "A"}
        self.alias = Mock()
        self.idle = Mock(return_value=True)

    def guard(self, slot="A"):
        return stock_install_guard(QUALIFIED_TARGET, system=self.system, stock_boot=self.boot,
                                   observed_partitions=lambda: self.partitions,
                                   expected_partitions=self.partitions, expected_slot=slot,
                                   expected_template=self.template, idle=self.idle, verify_alias=self.alias)

    def test_only_bound_inactive_aliases_are_eligible(self):
        self.assertEqual(self.guard(), "A")
        self.assertEqual([call.args for call in self.alias.call_args_list], [("bootB",), ("rootfsB",)])
        self.alias.reset_mock()
        with self.assertRaisesRegex(ValueError, "does not match the reviewed"):
            self.guard("B")
        self.alias.assert_not_called()

    def test_busy_or_mounted_inactive_slot_is_refused(self):
        self.idle.return_value = False
        with self.assertRaisesRegex(ValueError, "busy or its state is unknown"):
            self.guard()
        self.files["/proc/self/mountinfo"] += "\n2 0 179:7 / /other ro - ext4 /dev/mmcblk0p7 ro"
        self.alias.reset_mock()
        with self.assertRaisesRegex(ValueError, "mounted or held"):
            self.guard()
        self.alias.assert_not_called()
