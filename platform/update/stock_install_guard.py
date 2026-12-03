# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Read-only geometry and boot guard for the qualified stock installer."""

import os
from pathlib import Path
import re
import stat

import pair_storage

FACTORY_FIELDS = {"model": "model", "board": "board", "structure_revision": "struct_ver"}
QUALIFIED_TARGET = {"model": "F008", "board": "CR0CN240319C13", "structure_revision": "0"}
KEYBOX = "/usr/bin/keybox"


def factory_target(system):
    detected = {}
    for key, field in FACTORY_FIELDS.items():
        text = system.command([KEYBOX, "-r", field])
        matches = re.findall(rf"(?m)^{field} = ([A-Za-z0-9_-]{{1,64}})$", text)
        pair_storage.require(len(matches) == 1, "Factory model record is missing or ambiguous")
        detected[key] = matches[0]
    return detected


def verify_swu_alias(label):
    minor, _ = pair_storage.PAYLOADS[label]
    device = Path("/dev/by-name", label).stat()
    pair_storage.require(stat.S_ISBLK(device.st_mode) and device.st_rdev == os.makedev(179, minor),
                         "Stock updater alias does not identify the qualified inactive partition")


def stock_install_guard(target, *, system, stock_boot, observed_partitions, expected_partitions,
                        expected_slot, expected_template, idle, verify_alias=verify_swu_alias):
    """Return the protected running stock slot only if all guards agree."""
    require = pair_storage.require
    require(target == QUALIFIED_TARGET and factory_target(system) == target,
            "Installer does not match the qualified factory model")
    require(expected_slot in ("A", "B"), "Unsupported stock SWUpdate route")
    environment = stock_boot["environment"]()
    slot = stock_boot["selected"](environment)
    require(slot == expected_slot and environment.get("boot_fastboot") == "fastboot"
            and isinstance(expected_template, str) and environment.get("setargs_nand") == expected_template
            and expected_template.split().count("root=${nand_root}") == 1,
            "Running stock boot route does not match the reviewed settings")
    roots = [item[5:] for item in system.read("/proc/cmdline").split() if item.startswith("root=")]
    require(len(roots) == 1, "Stock boot arguments do not identify one root filesystem")
    mounted, held = pair_storage.block_usage(system)
    partitions = observed_partitions()
    pair_storage.qualify_layout(partitions, expected_partitions, slot, roots[0],
                                environment, mounted, held)
    for label in pair_storage.pair(slot):
        minor, _ = pair_storage.PAYLOADS[label]
        require(partitions[f"mmcblk0p{minor}"]["ro"] == "0", "Inactive stock target is read-only")
        verify_alias(label)
    require(idle() is True, "Printer is busy or its state is unknown")
    return slot
