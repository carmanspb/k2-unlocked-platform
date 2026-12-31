# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Write a bounded and shareable update support bundle."""

import io
import json
import os
from pathlib import Path
import re
import zipfile

import pair_storage
import pair_transaction
from update_boot import locked_state

STAGES = ("boot-request", "authenticate-installer", "load-runner", "read-installed",
          "preflight", "select-fallback", "write-boot", "write-rootfs",
          "arm-trial", "confirm-boot")
README = (
    b"K2 Unlocked firmware upgrade report\n\n"
    b"To help diagnose this failure, open an issue at\n"
    b"https://github.com/carmanspb/k2-unlocked/issues and attach update-report.zip.\n"
    b"Sharing the report is optional. Keep configuration backups private.\n"
)


def failure_report(update, attempt, previous, version, stage, writes_began, next_slot, checks=None):
    with locked_state(Path(update)) as state:
        return failure_report_locked(state, attempt, previous, version, stage, writes_began, next_slot, checks)


def failure_report_locked(state, attempt, previous, version, stage, writes_began, next_slot, checks=None):
    """Write a report within a transaction already holding the update lock."""
    pair_storage.require(isinstance(attempt, str) and re.fullmatch(r"[0-9a-f]{64}", attempt),
                         "Invalid report attempt")
    pair_storage.require(stage in STAGES and type(writes_began) is bool and next_slot in ("A", "B", None),
                         "Invalid firmware upgrade report state")
    pair_storage.require(all(value is None or isinstance(value, str)
                             and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,127}", value)
                             for value in (previous, version)), "Invalid report version")
    checks = checks or {}
    pair_storage.require(isinstance(checks, dict) and len(checks) <= 16
                         and all(re.fullmatch(r"[a-z][a-z0-9-]{0,63}", name)
                                 and result in ("passed", "failed", "skipped", "unknown")
                                 for name, result in checks.items()), "Invalid report checks")
    summary = {"schema": 1, "installed_version": previous, "requested_version": version,
               "failure_stage": stage, "writes_began": writes_began, "next_boot_slot": next_slot,
               "checks": checks}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("summary.json", json.dumps(summary, sort_keys=True, indent=2) + "\n")
    reports = state / "reports"
    reports.mkdir(mode=0o700, exist_ok=True)
    pair_transaction.state_directory(reports)
    destination = reports / attempt
    destination.mkdir(mode=0o700, exist_ok=True)
    pair_transaction.state_directory(destination)
    if not os.path.lexists(destination / "README.txt"):
        staged = destination / "readme.txt"
        if not os.path.lexists(staged):
            pair_transaction.publish(destination, staged.name, README)
        os.replace(staged, destination / "README.txt")
        pair_storage.sync_directory(destination)
    if not os.path.lexists(destination / "update-report.zip"):
        pair_transaction.publish(destination, "update-report.zip", buffer.getvalue())
    return destination
