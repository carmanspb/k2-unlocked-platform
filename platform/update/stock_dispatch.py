# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Dispatch guarded SWUpdate hooks against an independently approved session."""

import os
import re

from first_install import finish, preflight, readback, recovery_source
from update_boot import JOURNAL, locked_state
import pair_transaction

APPROVAL = "approval.json"
PREFLIGHT = "preflight.json"


def verify_trial(base, slot, target, digest, template, backend, environment, rtc):
    handoff = pair_transaction.load(base / "system/platform", "update-handoff.json")
    journal = pair_transaction.load(base / "update", JOURNAL)
    pair_transaction.require(handoff["target_slot"] == target and handoff["manifest_sha256"] == digest
                             and journal["slot"] == target and journal["mode"] == "trial"
                             and rtc == "0x5f" and backend["selected"](environment) == slot,
                             "SWUpdate did not leave the approved one-time trial armed")
    original = dict(environment, boot_fastboot=backend["STOCK_FASTBOOT"])
    pair_transaction.require(backend["environment_digest"](original) == journal["environment_sha256"]
                             and environment.get("boot_fastboot")
                             == backend["one_shot_route"](original, target, "trial", template),
                             "Boot environment differs from the approved one-time trial")


def dispatch(state, phase, slot, package, trust, verifier, update, platform, *, guard, arm,
             verify_block=readback):
    pair_transaction.require(phase in ("preinst", "postinst") and slot in ("A", "B"),
                             "Unsupported stock install callback")
    with locked_state(state) as state:
        approval = pair_transaction.load(state, APPROVAL)
        digest = approval.get("manifest_sha256") if isinstance(approval, dict) else None
        pair_transaction.require(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
                                 and approval.get("slot") == slot, "Stock SWUpdate route was not approved")
        recovery = approval.get("recovery", False)
        pair_transaction.require(type(recovery) is bool, "Invalid stock recovery mode")
        checkpoint = {"slot": slot, "manifest_sha256": digest}

        def guard_approved(target):
            result = guard(target, approval)
            pair_transaction.require(result == slot, "Qualified stock slot differs from the SWUpdate route")
            return result

        def review_recovery(stock, approved_digest, manifest):
            recovery_source(update, platform, {"A": "B", "B": "A"}[stock], approved_digest, manifest)

        if phase == "preinst":
            pair_transaction.require(not os.path.lexists(state / PREFLIGHT), "Stock install is already prepared")
            preflight(package, trust, verifier, guard=guard_approved, expected_digest=digest,
                      review=review_recovery if recovery else None)
            pair_transaction.save(state, PREFLIGHT, checkpoint)
            return
        pair_transaction.require(pair_transaction.load(state, PREFLIGHT) == checkpoint,
                                 "First-install postflight does not match the successful preflight")
        finish(package, trust, verifier, update, platform, guard=guard_approved,
               arm=lambda directory, target: arm(directory, target, approval),
               verify_block=verify_block, expected_digest=digest, recovery=recovery)
