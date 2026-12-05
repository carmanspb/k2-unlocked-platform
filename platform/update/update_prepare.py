# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Prepare a manually approved update on UDISK before requesting RAM boot."""

import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import tarfile
import tempfile

import pair_storage
import pair_transaction
from update_boot import JOURNAL, locked_state
from update_report import failure_report_locked

BACKUP_LIMIT = 64 * 1024 * 1024
BRIDGE_CONFIG = "creality-bridge.json"
BRIDGE_CONFIG_LIMIT = 64 * 1024
PREPARATION_FILES = ("request.json", "installed.json", "config-backup.tar", "config-backup.json")


def bridge_backup(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        pair_storage.require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "Invalid Creality Bridge config")
        data = stream.read(BRIDGE_CONFIG_LIMIT + 1)
    pair_storage.require(len(data) <= BRIDGE_CONFIG_LIMIT, "Creality Bridge config exceeds its backup limit")
    config = json.loads(data)
    pair_storage.require(isinstance(config, dict) and isinstance(config.get("cloud", {}), dict),
                         "Invalid Creality Bridge config")
    cloud = config.get("cloud", {})
    if "registration_key" in cloud:
        del cloud["registration_key"]
        data = (json.dumps(config, indent=2) + "\n").encode()
    return data


def backup_config(config, update):
    """Archive the actual config tree, excluding previous backup archives."""
    config = Path(config)
    pair_storage.require(not config.is_symlink() and config.is_dir(), "Invalid settings directory")
    destination = update / "config-backup.tar"
    with tempfile.NamedTemporaryFile(dir=update, prefix=".config-backup-", delete=False) as output:
        temporary = Path(output.name)
        try:
            size = 0

            def include(entry):
                nonlocal size
                relative = Path(entry.name)
                if len(relative.parts) > 1 and relative.parts[1] == "backups":
                    return None
                if relative.parts == ("config", BRIDGE_CONFIG):
                    return None
                pair_storage.require(entry.isdir() or entry.isfile(), "Unsupported settings backup file")
                size += entry.size + 2048
                pair_storage.require(size <= BACKUP_LIMIT - 10240, "Settings backup exceeds its limit")
                return entry

            with tarfile.open(fileobj=output, mode="w", format=tarfile.PAX_FORMAT) as archive:
                archive.add(config, arcname="config", recursive=True, filter=include)
                bridge = config / BRIDGE_CONFIG
                if os.path.lexists(bridge):
                    data = bridge_backup(bridge)
                    entry = tarfile.TarInfo(f"config/{BRIDGE_CONFIG}")
                    info = bridge.lstat()
                    entry.uid, entry.gid, entry.mode = info.st_uid, info.st_gid, info.st_mode & 0o777
                    entry.size = len(data)
                    archive.addfile(entry, io.BytesIO(data))
            output.flush()
            os.fsync(output.fileno())
            length = output.tell()
            pair_storage.require(0 < length <= BACKUP_LIMIT, "Settings archive exceeds its limit")
            output.seek(0)
            digest = hashlib.file_digest(output, "sha256").hexdigest()
            os.link(temporary, destination, follow_symlinks=False)
            return {"sha256": digest, "size": length}
        finally:
            temporary.unlink()
            pair_storage.sync_directory(update)


def verify_preparation(state, digest, trust, verifier, installed):
    for name in (*PREPARATION_FILES, JOURNAL):
        pair_storage.require(not os.path.lexists(state / name), "Previous update requires reconciliation")
    package = state / "pending" / digest
    for directory in (package.parent, package):
        info = directory.lstat()
        pair_storage.require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
                             and not info.st_mode & 0o022, "Unsafe staged installer directory")
    signed = verifier["bounded"](package / "update-manifest.json", verifier["MAX_MANIFEST"])
    pair_storage.require(hashlib.sha256(signed).hexdigest() == digest,
                         "Installer differs from the user-approved version")
    manifest = verifier["verify"](package, trust, expected_manifest=signed)
    verifier["verify_upgrade"](manifest, installed["version"], installed["target"], installed["kernel"])
    pair_storage.require(installed["slot"] in ("A", "B"), "Unknown installed slot")
    return manifest


def undo_unarmed_preparation(state, restore):
    # Once the boot journal exists the bootloader may own a request.
    # Retain the recovery records and keep application services stopped.
    if not os.path.lexists(state / JOURNAL):
        try:
            for name in PREPARATION_FILES:
                (state / name).unlink(missing_ok=True)
            pair_storage.sync_directory(state)
        finally:
            restore()


def prepare(update, config, digest, trust, verifier, installed, *, idle, quiesce, restore, arm):
    """Verify an explicitly selected package, publish durable inputs, then arm."""
    pair_storage.require(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest),
                         "Invalid approved installer digest")
    with locked_state(update) as state:
        manifest = verify_preparation(state, digest, trust, verifier, installed)
        pair_storage.require(idle() is True, "Printer is busy or its state is unknown")
        try:
            quiesce()
            backup = backup_config(config, state)
            pair_transaction.save(state, "config-backup.json", backup)
            pair_transaction.save(state, "installed.json", dict(installed, manifest_sha256=digest))
            pair_transaction.save(state, "request.json", {
                "schema": 1, "manifest_sha256": digest, "from_version": installed["version"],
                "version": manifest["version"], "slot": installed["slot"], "backup_sha256": backup["sha256"],
            })
            arm(state, installed["slot"])
        except Exception:
            undo_unarmed_preparation(state, restore)
            raise


def retire_confirmed(update, backups, digest, version, slot):
    """Archive the settings backup and retire the matching confirmed request."""
    pair_storage.require(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest),
                         "Invalid confirmed installer digest")
    with locked_state(update) as state:
        request_path = state / "request.json"
        names = ("config-backup.tar", "config-backup.json", "installed.json")
        pair_storage.require(not os.path.lexists(state / JOURNAL), "Boot request still needs reconciliation")
        if not os.path.lexists(request_path):
            pair_storage.require(not any(os.path.lexists(state / name) for name in names),
                                 "Unmatched update records remain")
            return
        request = pair_transaction.load(state, "request.json")
        pair_storage.require((request["manifest_sha256"], request["version"], request["slot"])
                             == (digest, version, slot), "Confirmed trial does not match the pending update")
        pair_storage.require(backups.is_dir() and not backups.is_symlink()
                             and not any(parent.is_symlink() for parent in backups.parents),
                             "Unsafe settings backup destination")
        source = state / "config-backup.tar"
        destination = backups / f"firmware-{digest}.tar"
        if os.path.lexists(source):
            info = source.lstat()
            pair_storage.require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                                 and stat.S_IMODE(info.st_mode) == 0o600, "Unsafe settings backup")
            try:
                os.link(source, destination, follow_symlinks=False)
            except FileExistsError:
                existing = destination.lstat()
                pair_storage.require((info.st_dev, info.st_ino) == (existing.st_dev, existing.st_ino),
                                     "Settings backup destination already exists")
        descriptor = os.open(destination, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            pair_storage.require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                                 and stat.S_IMODE(info.st_mode) == 0o600
                                 and 0 < info.st_size <= BACKUP_LIMIT
                                 and hashlib.file_digest(stream, "sha256").hexdigest() == request["backup_sha256"],
                                 "Archived settings backup could not be verified")
        pair_storage.sync_directory(backups)
        for name in names:
            (state / name).unlink(missing_ok=True)
        pair_storage.sync_directory(state)
        request_path.unlink()
        pair_storage.sync_directory(state)


def recover_unentered(update, platform, running, boot):
    """Reconcile a maintenance request that returned to the confirmed K2 slot."""
    with locked_state(update) as state:
        if not os.path.lexists(state / JOURNAL) or os.path.lexists(platform / "update-handoff.json"):
            return False
        intent = pair_transaction.load(state, JOURNAL)
        slot, version = running
        pair_storage.require(isinstance(intent, dict), "Invalid one-time boot journal")
        if (intent.get("slot"), intent.get("mode")) != (slot, "maintenance"):
            return False
        backend = boot.backend
        backend["verify_devices"]()
        pair_storage.require(backend["selected"](backend["environment"]()) == slot,
                             "Confirmed slot is no longer the persistent default")
        request = None
        if os.path.lexists(state / "request.json"):
            request = pair_transaction.load(state, "request.json")
            pair_storage.require((request["slot"], request["from_version"]) == (slot, version),
                                 "Interrupted update does not belong to the running firmware")

        def retire_preparation():
            if request is not None:
                try:
                    failure_report_locked(state, request["manifest_sha256"], version, request["version"],
                                          "boot-request", False, slot, {"maintenance-entry": "unknown"})
                except (OSError, ValueError) as error:
                    print(f"Could not save interrupted boot report: {error}", file=sys.stderr)
            for name in PREPARATION_FILES[1:] + PREPARATION_FILES[:1]:
                (state / name).unlink(missing_ok=True)
            pair_storage.sync_directory(state)

        boot.reconcile_locked(state, slot, "maintenance", before_retire=retire_preparation)
        return True
