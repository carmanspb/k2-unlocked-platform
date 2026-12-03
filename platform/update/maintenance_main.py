# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Incoming installer entry point executed after trusted RAM verification."""

import glob
import os
from pathlib import Path

from maintenance_runtime import MaintenanceRuntime
from maintenance_screen import show
from maintenance_transaction import ApprovedUpdate, MaintenanceIO, apply_update
import pair_transaction
from update_manifest import require, verify_boot_identity
from update_report import failure_report


class LiveInventory:
    def read(self, path, limit=4096):
        with Path(path).open("rb") as stream:
            data = stream.read(limit + 1)
        require(len(data) <= limit, "Maintenance inventory record is too large")
        return data.decode("utf-8").strip()

    def paths(self, pattern):
        return [Path(name) for name in sorted(glob.glob(pattern))]


def installed_snapshot(update, request, running_release):
    snapshot = pair_transaction.load(update, "installed.json")
    require(isinstance(snapshot, dict)
            and set(snapshot) == {"version", "target", "kernel", "slot", "partitions", "manifest_sha256"}
            and isinstance(snapshot["kernel"], dict) and isinstance(snapshot["partitions"], dict)
            and isinstance(snapshot["target"], dict), "Invalid installed firmware snapshot")
    require((snapshot["version"], snapshot["slot"], snapshot["manifest_sha256"], snapshot["kernel"].get("release"))
            == (request.from_version, request.slot, request.manifest_sha256, running_release),
            "Installed firmware snapshot does not match the request or running kernel")
    return snapshot


def apply(request, package, trust):
    approval = ApprovedUpdate(**{name: value for name, value in request.items() if name != "schema"})
    update = package.parent.parent

    def report(stage, writes_began, checks):
        next_slot = None
        if runtime is not None:
            try:
                next_slot = runtime.default_slot()
            except (OSError, ValueError):
                pass
        destination = None
        try:
            destination = failure_report(update, approval.manifest_sha256, approval.from_version,
                                         approval.version, stage, writes_began, next_slot, checks)
        finally:
            show("failed", installed_slot=approval.slot, next_slot=next_slot, report=destination, reason=stage)

    def kernel_check(path, kernel):
        show("checking")
        verify_boot_identity(path, kernel)

    runtime = None
    try:
        snapshot = installed_snapshot(update, approval, os.uname().release)
    except (OSError, ValueError):
        report("read-installed", False, {"installed-firmware": "failed"})
        raise
    runtime = MaintenanceRuntime(LiveInventory(), update, snapshot, verify_kernel=kernel_check, report=report)
    apply_update(package, trust, approval, runtime.transaction_io(MaintenanceIO))
