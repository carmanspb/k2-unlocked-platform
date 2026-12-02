# SPDX-License-Identifier: GPL-2.0-only
"""Verify a first-install slot staged by SWUpdate before arming a trial."""

import hashlib
import os

import pair_storage
import pair_transaction
from stock_signature import verify_signature
from update_boot import locked_state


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


def preflight(package, trust, verifier, *, guard, expected_digest=None):
    """Verify the signed package and independently check the stock slot before writes."""
    _, manifest = verify_package(package, trust, verifier, expected_digest)
    stock = guard(manifest["target"])
    targets = pair_storage.pair(stock)
    for payload, label in zip(("boot.img", "rootfs.ext4"), targets):
        size = manifest["payloads"][payload]["size"]
        pair_storage.require(0 < size <= pair_storage.PAYLOADS[label][1], "First-install payload does not fit")
    verifier["verify_boot_identity"](package / "boot.img", manifest["kernel"])
    return stock


def finish(package, trust, verifier, update, platform, *, guard, arm, verify_block=readback,
           expected_digest=None):
    """Run a fresh stock/slot guard before readback and again before arming."""
    signed, manifest = verify_package(package, trust, verifier, expected_digest)
    with locked_state(update) as state:
        platform = pair_transaction.state_directory(platform)
        pair_storage.require(not os.path.lexists(platform / "update-handoff.json"),
                             "An installation handoff already exists")
        stock = guard(manifest["target"])
        target = {"A": "B", "B": "A"}.get(stock)
        pair_storage.require(target is not None, "Unsupported first-install slot arrangement")
        for filename, name in (("boot.img", "boot"), ("rootfs.ext4", "rootfs")):
            verify_block(name + target, manifest["payloads"][filename])
        pair_storage.require(guard(manifest["target"]) == stock, "Stock boot state changed during readback")
        pair_transaction.save(platform, "update-handoff.json", {
            "schema": 1, "phase": "trial-armed", "manifest_sha256": hashlib.sha256(signed).hexdigest(),
            "from_version": None, "version": manifest["version"], "target_slot": target,
            "kernel_release": manifest["kernel"]["release"],
        })
        arm(state, target)
