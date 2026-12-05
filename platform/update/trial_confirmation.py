# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""One-time promotion policy shared by first installation and updates."""

import re
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Trial:
    attempt: str
    slot: str
    fallback: str
    version: str
    kernel: str

    def __post_init__(self):
        if not self.attempt or not re.fullmatch(r"[0-9a-f]{64}", self.attempt):
            raise ValueError("Invalid trial identifier")
        if {self.slot, self.fallback} != {"A", "B"}:
            raise ValueError("Invalid trial slots")
        if not self.version or not self.kernel:
            raise ValueError("Incomplete trial identity")


@dataclass(frozen=True)
class ConfirmationIO:
    running_identity: Callable[[], tuple[str, str, str]]
    default_slot: Callable[[], str | None]
    check_health: Callable[[], str | None]
    set_default: Callable[[str], None]
    persist: Callable[[str, str | None], None]
    publish: Callable[[str, str | None], None]
    disable: Callable[[], None]


def promote(trial, io, finish):
    io.persist("promoting", None)
    try:
        io.set_default(trial.slot)
    except (OSError, ValueError):
        # The write can succeed despite an error. Decide from readback.
        pass
    try:
        selected = io.default_slot()
    except (OSError, ValueError):
        selected = None
    if selected == trial.slot:
        return finish("confirmed")
    if selected == trial.fallback:
        return finish("failed", "promotion-refused")
    # Keep the durable promotion intent. Confirmation cannot make a claim
    # while the boot settings cannot be read back.
    io.publish("promoting", "default-unverified")
    return "promoting"


def confirm(trial: Trial, state: str, io: ConfirmationIO) -> str:
    """Run one attempt. Persist intent before changing the boot default."""
    if state == "failed":
        return "failed"
    if state not in ("trial-armed", "checking", "promoting", "confirmed"):
        raise ValueError("Unrecognized boot confirmation state")
    expected = (trial.slot, trial.version, trial.kernel)
    if io.running_identity() != expected:
        # In particular, a fallback boot must never promote the other slot.
        return "unmatched"
    if state == "confirmed":
        io.publish("confirmed", None)
        io.disable()
        return "confirmed"

    def finish(result, reason=None):
        io.persist(result, reason)
        io.publish(result, reason)
        if result == "confirmed":
            io.disable()
        return result

    selected = io.default_slot()
    if state == "promoting" and selected == trial.slot:
        # The durable intent precedes the boot write. Complete the receipt if
        # interruption happened after the hardware accepted the selection.
        return finish("confirmed")
    if selected != trial.fallback:
        return finish("failed", "unexpected-default")
    if state in ("checking", "promoting"):
        return finish("failed", "interrupted-confirmation")

    io.persist("checking", None)
    io.publish("checking", None)
    reason = io.check_health()
    if reason is not None:
        return finish("failed", reason)
    if io.default_slot() != trial.fallback or io.running_identity() != expected:
        return finish("failed", "boot-state-changed")

    return promote(trial, io, finish)
