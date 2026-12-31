# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Bind maintenance writes to the qualified K2 Plus eMMC and RAM root."""

import re

import pair_storage
import pair_transaction


def mounted_root(mountinfo):
    roots = []
    for row in mountinfo.splitlines():
        fields = row.split()
        if len(fields) >= 10 and fields[4] == "/" and "-" in fields[6:]:
            roots.append((fields[2], fields[fields.index("-", 6) + 1]))
    return roots


class MaintenanceStorage:
    def __init__(self, system, expected_partitions, installed_slot, default_slot):
        self.system = system
        self.expected_partitions = expected_partitions
        self.installed_slot = installed_slot
        self.default_slot = default_slot

    def inventory(self):
        partitions = {}
        for path in self.system.paths("/sys/class/block/mmcblk0p*"):
            if not re.fullmatch(r"mmcblk0p[1-9][0-9]*", path.name):
                raise ValueError("Unexpected eMMC partition")
            fields = {name: self.system.read(str(path / name), 128)
                      for name in ("dev", "partition", "ro", "size", "start")}
            labels = [line.removeprefix("PARTNAME=") for line in self.system.read(
                str(path / "uevent"), 4096).splitlines() if line.startswith("PARTNAME=")]
            pair_storage.require(len(labels) == 1, "Missing factory partition label")
            fields["label"] = labels[0]
            partitions[path.name] = fields
        return partitions

    def _guard(self, slot, fallback):
        pair_storage.require(slot == self.installed_slot and {slot, fallback} == {"A", "B"},
                             "Update targets do not match the installed slot")
        args = self.system.read("/proc/cmdline").split()
        roots = [arg for arg in args if arg.startswith("root=")]
        minor = pair_storage.PAYLOADS["rootfs" + slot][0]
        require = pair_storage.require
        require(args.count("k2_maintenance=1") == 1 and roots == [f"root=/dev/mmcblk0p{minor}"],
                "Kernel did not enter maintenance for the installed slot")
        mountinfo = self.system.read("/proc/self/mountinfo", 128 * 1024)
        roots = mounted_root(mountinfo)
        pair_storage.require(len(roots) == 1 and roots[0][0].startswith("0:")
                             and roots[0][1] in ("rootfs", "ramfs", "tmpfs"),
                             "Maintenance must run from an isolated RAM root")
        mounted, held = pair_storage.block_usage(self.system)
        partitions = self.inventory()
        pair_storage.require(partitions == self.expected_partitions and partitions,
                             "Factory partition map changed since approval")
        pair_storage.validate_partition_map(partitions)
        for label, (minor, _) in pair_storage.PAYLOADS.items():
            fields = partitions[f"mmcblk0p{minor}"]
            pair_storage.require(fields["dev"] not in mounted and f"mmcblk0p{minor}" not in held,
                                 "Firmware partition is mounted or held")
            if label.endswith(slot):
                pair_storage.require(fields["ro"] == "0", "Candidate partition is read-only")

    def check_targets(self, slot, fallback, payloads):
        self._guard(slot, fallback)
        for payload, label in (("boot.img", "boot"), ("rootfs.ext4", "rootfs")):
            capacity = pair_storage.PAYLOADS[label + slot][1]
            pair_storage.require(0 < payloads[payload]["size"] <= capacity, "Payload does not fit")

    def write_and_verify(self, slot, payload, source, expected, *, observe=None):
        fallback = self.default_slot()
        pair_storage.require(slot == self.installed_slot and {slot, fallback} == {"A", "B"},
                             "Refusing a write to the selected fallback")
        self._guard(slot, fallback)
        labels = {"boot.img": "boot", "rootfs.ext4": "rootfs"}
        pair_storage.require(payload in labels, "Unexpected maintenance payload")
        options = {"observe": observe} if observe is not None else {}
        pair_transaction.write_payload(labels[payload] + slot, fallback, source,
                                       expected["size"], expected["sha256"], **options)
