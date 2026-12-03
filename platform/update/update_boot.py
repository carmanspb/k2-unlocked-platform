# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Persist and reconcile updater-owned one-time boot requests."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import runpy

import pair_storage
import pair_transaction


JOURNAL = "boot-request.json"
TEMPLATE = Path("/etc/k2-unlocked/boot-argument-template")


def boot_template(path=TEMPLATE):
    with path.open("rb") as stream:
        data = stream.read(2049)
    pair_storage.require(0 < len(data) <= 2048 and data.endswith(b"\n") and data.count(b"\n") == 1,
                         "Invalid qualified boot template")
    template = data[:-1].decode("ascii")
    pair_storage.require(template.startswith("setenv bootargs ") and
                         template.split().count("root=${nand_root}") == 1,
                         "Invalid qualified boot arguments")
    return template


class UpdateBoot:
    def __init__(self, state, qualified_template, backend=None, **options):
        self.state = Path(state)
        self.template = qualified_template
        self.backend = backend if backend is not None else runpy.run_path(
            str(Path(__file__).with_name("boot-selection")))
        self.options = options

    def arm(self, slot, mode):
        with locked_state(self.state) as state:
            self.arm_locked(state, slot, mode)

    def arm_locked(self, state, slot, mode):
        """Arm within an update transaction that already holds the state lock."""
        pair_storage.require(state == self.state.absolute(), "Mismatched boot journal directory")
        self.backend["verify_devices"]()
        pair_storage.require(not os.path.lexists(state / JOURNAL),
                             "Previous one-time boot request still needs reconciliation")
        self.backend["arm_one_shot"](
            slot, mode, self.template,
            lambda intent: pair_transaction.save(state, JOURNAL, intent), **self.options)

    def reconcile(self, slot, mode):
        with locked_state(self.state) as state:
            self.reconcile_locked(state, slot, mode)

    def reconcile_locked(self, state, slot, mode, *, before_retire=None):
        pair_storage.require(state == self.state.absolute(), "Mismatched boot journal directory")
        self.backend["verify_devices"]()
        intent = pair_transaction.load(state, JOURNAL)
        pair_storage.require(isinstance(intent, dict) and
                             (intent.get("slot"), intent.get("mode")) == (slot, mode),
                             "One-time boot journal does not match the update phase")
        self.backend["restore_one_shot"](intent, self.template, **self.options)
        if before_retire:
            before_retire()
        (state / JOURNAL).unlink()
        pair_storage.sync_directory(state)


@contextmanager
def locked_state(path):
    state = pair_transaction.state_directory(path)
    descriptor = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield state
    finally:
        os.close(descriptor)
