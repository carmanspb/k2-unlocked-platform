# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Verify a first-install slot staged by SWUpdate before arming a trial."""

import hashlib
import os
import re
import stat

import pair_storage
import pair_transaction
from stock_signature import verify_signature
from update_boot import JOURNAL, locked_state


def recovery_source(update, platform, target, digest, manifest):
    """Validate the durable records from an interrupted write before retrying."""
    update = pair_transaction.state_directory(update)
    platform = pair_transaction.state_directory(platform)
    require = pair_transaction.require
    require(not os.path.lexists(update / JOURNAL)
            and not os.path.lexists(platform / "update-handoff.json"),
            "An earlier boot request or installation handoff still exists")
    request = pair_transaction.load(update, "request.json")
    installed = pair_transaction.load(update, "installed.json")
    previous = installed["version"]
    require(previous in manifest["supported_from"]
            and (installed["target"], installed["slot"], installed["manifest_sha256"])
            == (manifest["target"], target, digest)
            and (request["schema"], request["from_version"], request["version"],
                 request["slot"], request["manifest_sha256"])
            == (1, previous, manifest["version"], target, digest),
            "Recovery installer differs from the interrupted update")
    receipt = pair_transaction.load(update, "config-backup.json")
    require(re.fullmatch(r"[0-9a-f]{64}", request["backup_sha256"]) is not None
            and receipt["sha256"] == request["backup_sha256"]
            and type(receipt["size"]) is int and 0 < receipt["size"] <= 64 * 1024 * 1024,
            "Invalid recovery settings backup receipt")
    fd = os.open(update / "config-backup.tar", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600
                and info.st_size == receipt["size"], "Unsafe recovery settings backup")
        backup = hashlib.sha256()
        for chunk in iter(lambda: stream.read(pair_storage.CHUNK), b""):
            backup.update(chunk)
        require(backup.hexdigest() == receipt["sha256"], "Recovery settings backup differs")
    return previous


def readback(name, expected):
    size = expected["size"]
    pair_storage.require(type(size) is int and 0 < size <= pair_storage.PAYLOADS[name][1],
                         "First-install payload does not fit")
    digest = hashlib.sha256()
    with os.fdopen(pair_storage.block_open(name), "rb") as stream:
        remaining = size
        while remaining:
            data = stream.read(min(pair_storage.CHUNK, remaining))
            pair_storage.require(data, "Incomplete first-install readback")
            digest.update(data)
            remaining -= len(data)
    pair_storage.require(digest.hexdigest() == expected["sha256"], "First-install readback differs")


def verify_package(package, trust, verifier, expected_digest=None):
    signed = verifier["bounded"](package / "update-manifest.json", verifier["MAX_MANIFEST"])
    if expected_digest is not None:
        pair_storage.require(hashlib.sha256(signed).hexdigest() == expected_digest,
                             "First-install package differs from the approved manifest")
    manifest = verifier["verify"](package, trust, expected_manifest=signed, signature_check=verify_signature)
    return signed, manifest


def preflight(package, trust, verifier, *, guard, expected_digest=None, review=None):
    """Verify the signed package and independently check the stock slot before writes."""
    signed, manifest = verify_package(package, trust, verifier, expected_digest)
    stock = guard(manifest["target"])
    if review is not None:
        review(stock, hashlib.sha256(signed).hexdigest(), manifest)
    targets = pair_storage.pair(stock)
    for payload, label in zip(("boot.img", "rootfs.ext4"), targets):
        size = manifest["payloads"][payload]["size"]
        pair_storage.require(0 < size <= pair_storage.PAYLOADS[label][1], "First-install payload does not fit")
    verifier["verify_boot_identity"](package / "boot.img", manifest["kernel"])
    return stock


def finish(package, trust, verifier, update, platform, *, guard, arm, verify_block=readback,
           expected_digest=None, recovery=False):
    """Run a fresh stock/slot guard before readback and again before arming."""
    signed, manifest = verify_package(package, trust, verifier, expected_digest)
    with locked_state(update) as state:
        platform = pair_transaction.state_directory(platform)
        pair_storage.require(not os.path.lexists(platform / "update-handoff.json"),
                             "An installation handoff already exists")
        stock = guard(manifest["target"])
        target = {"A": "B", "B": "A"}.get(stock)
        pair_storage.require(target is not None, "Unsupported first-install slot arrangement")
        previous = recovery_source(state, platform, target, hashlib.sha256(signed).hexdigest(), manifest) if recovery else None
        for filename, name in (("boot.img", "boot"), ("rootfs.ext4", "rootfs")):
            verify_block(name + target, manifest["payloads"][filename])
        pair_storage.require(guard(manifest["target"]) == stock, "Stock boot state changed during readback")
        pair_transaction.save(platform, "update-handoff.json", {
            "schema": 1, "phase": "trial-armed", "manifest_sha256": hashlib.sha256(signed).hexdigest(),
            "from_version": previous, "version": manifest["version"], "target_slot": target,
            "kernel_release": manifest["kernel"]["release"],
        })
        arm(state, target)
