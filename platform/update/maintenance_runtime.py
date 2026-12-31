# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Connect the installer transaction to Platform's guarded RAM backends."""

import hashlib
import os
from pathlib import Path
import stat

from maintenance_storage import MaintenanceStorage
from maintenance_screen import show
import pair_transaction
from update_boot import UpdateBoot, boot_template


class MaintenanceRuntime:
    def __init__(self, system, update, installed, *, verify_kernel, report, boot=None):
        self.update = Path(update)
        self.platform = self.update.parent / "system/platform"
        self.installed = installed
        self.verify_kernel = verify_kernel
        self.report = report
        self.boot = boot if boot is not None else UpdateBoot(self.update, boot_template())
        self.storage = MaintenanceStorage(
            system, installed["partitions"], installed["slot"], self.default_slot)

    def default_slot(self):
        backend = self.boot.backend
        backend["verify_devices"]()
        return backend["selected"](backend["environment"]())

    def select_fallback(self, slot):
        expected = {"A": "B", "B": "A"}[self.installed["slot"]]
        pair_transaction.require(slot == expected, "Refusing to select an unexpected fallback")
        backend = self.boot.backend
        backend["verify_devices"]()
        backend["promote"](slot)

    def read_installed(self):
        return tuple(self.installed[name] for name in ("version", "target", "kernel", "slot"))

    def check_backup(self, expected):
        pair_transaction.state_directory(self.update)
        receipt = pair_transaction.load(self.update, "config-backup.json")
        pair_transaction.require(isinstance(receipt, dict) and set(receipt) == {"sha256", "size"}
                                 and receipt["sha256"] == expected
                                 and type(receipt["size"]) is int
                                 and 0 < receipt["size"] <= 64 * 1024 * 1024,
                                 "Invalid settings backup receipt")
        backup = self.update / "config-backup.tar"
        descriptor = os.open(backup, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            pair_transaction.require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                                     and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600
                                     and info.st_size == receipt["size"], "Unsafe settings backup")
            data = hashlib.sha256()
            remaining = info.st_size
            while remaining:
                chunk = stream.read(min(remaining, 128 * 1024))
                pair_transaction.require(chunk, "Truncated settings backup")
                remaining -= len(chunk)
                data.update(chunk)
            pair_transaction.require(not stream.read(1) and data.hexdigest() == expected,
                                     "Settings backup readback mismatch")

    def publish_handoff(self, handoff):
        show("verifying")
        pair_transaction.save(self.platform, "update-handoff.json", handoff)

    def write_and_verify(self, slot, payload, source, expected):
        show("writing")
        self.storage.write_and_verify(slot, payload, source, expected)

    def check_targets(self, slot, fallback, payloads):
        pair_transaction.state_directory(self.platform)
        pair_transaction.require(not os.path.lexists(self.platform / "update-handoff.json"),
                                 "Previous firmware upgrade handoff still needs reconciliation")
        self.storage.check_targets(slot, fallback, payloads)
        backend = self.boot.backend
        backend["verify_devices"]()
        environment = backend["environment"]()
        backend["selected"](environment)
        pair_transaction.require(environment.get("boot_fastboot") == backend["STOCK_FASTBOOT"]
                                 and environment.get("setargs_nand") == self.boot.template
                                 and backend["RTC_FLAG"].read_text().strip() == "0x0",
                                 "Boot route or RTC request changed during maintenance")

    def arm_trial(self, slot):
        pair_transaction.require(slot == self.installed["slot"], "Refusing to arm an unexpected slot")
        self.boot.arm(slot, "trial")

    def transaction_io(self, constructor):
        return constructor(
            read_installed=self.read_installed,
            check_targets=self.check_targets,
            check_backup=self.check_backup,
            check_kernel=self.verify_kernel,
            default_slot=self.default_slot,
            select_fallback=self.select_fallback,
            write_and_verify=self.write_and_verify,
            publish_handoff=self.publish_handoff,
            arm_trial=self.arm_trial,
            report=self.report,
        )
