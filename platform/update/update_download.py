# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Download the shared installer and stage only its signed OTA files."""

import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile
import time
from urllib.request import Request, urlopen

import pair_storage
import pair_transaction

PAYLOADS = {"boot.img", "rootfs.ext4", "maintenance.cpio", "update-manifest.json", "update-manifest.sig"}
METADATA = {"sw-description", "sw-description.sig", "cpio_item_md5",
            "first-install-A.sh", "first-install-B.sh"}
CHUNK = 128 * 1024


def copy_member(read, destination, name, length, header, report):
    remaining = length
    checksum = 0
    output = None
    if name in PAYLOADS:
        descriptor = os.open(destination / name,
                             os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        output = os.fdopen(descriptor, "wb")
    try:
        while remaining:
            chunk = read(min(remaining, CHUNK))
            remaining -= len(chunk)
            if output:
                output.write(chunk)
            if header[:6] == b"070702":
                checksum = (checksum + sum(chunk)) & 0xffffffff
            report()
        if output:
            output.flush()
            os.fsync(output.fileno())
    finally:
        if output:
            output.close()
    return checksum


def unpack(stream, destination, total, progress):
    position = 0
    seen = set()

    def read(length):
        nonlocal position
        pair_storage.require(position + length <= total, "Installer exceeds the advertised size")
        data = stream.read(length)
        pair_storage.require(len(data) == length, "Truncated installer")
        position += length
        return data

    while True:
        header = read(110)
        pair_storage.require(header[:6] in (b"070701", b"070702")
                             and re.fullmatch(rb"[A-Fa-f0-9]{104}", header[6:]), "Invalid installer archive")
        fields = [int(header[index:index + 8], 16) for index in range(6, 110, 8)]
        mode, links, length, namesize, expected_crc = (fields[index] for index in (1, 4, 6, 11, 12))
        pair_storage.require(1 < namesize <= 64, "Invalid installer member name")
        raw_name = read(namesize)
        pair_storage.require(raw_name.endswith(b"\0"), "Invalid installer member name")
        name = raw_name[:-1].decode("ascii")
        pair_storage.require(not any(read(-position % 4)), "Invalid installer filename padding")
        if name == "TRAILER!!!":
            pair_storage.require(length == 0 and PAYLOADS <= seen and total - position < 4096
                                 and not any(read(total - position)) and not stream.read(1),
                                 "Incomplete or oversized installer archive")
            return
        pair_storage.require(name in PAYLOADS | METADATA and name not in seen and stat.S_ISREG(mode)
                             and links == 1 and length > 0, "Unexpected installer archive member")
        seen.add(name)
        if name in METADATA:
            pair_storage.require(length <= 256 * 1024, "Installer metadata exceeds its size limit")
        checksum = copy_member(read, destination, name, length, header,
                               lambda: progress(position * 100 // total))
        pair_storage.require(checksum == expected_crc and not any(read(-position % 4)),
                             "Installer checksum or padding differs")


def stage_release(update, release, trust, verifier, progress, *, open_response=urlopen):
    pending = pair_transaction.state_directory(Path(update) / "pending")
    total = release["size"]
    pair_storage.require(type(total) is int and 0 < total <= 1024 * 1024 * 1024, "Invalid installer size")
    request = Request(release["url"], headers={"User-Agent": "K2-Unlocked-Updater"})
    deadline = time.monotonic() + 1800

    def report(percent):
        pair_storage.require(time.monotonic() < deadline, "Installer download timed out")
        progress(percent)

    with tempfile.TemporaryDirectory(dir=pending, prefix=".download-") as temporary:
        stage = Path(temporary)
        with open_response(request, timeout=20) as response:
            unpack(response, stage, total, report)
        signed = verifier["bounded"](stage / "update-manifest.json", verifier["MAX_MANIFEST"])
        manifest = verifier["verify"](stage, trust, expected_manifest=signed)
        pair_storage.require(manifest["version"] == release["version"], "Installer version differs from release")
        digest = hashlib.sha256(signed).hexdigest()
        destination = pending / digest
        pair_storage.sync_directory(stage)
        if os.path.lexists(destination):
            pair_transaction.state_directory(destination)
            verifier["verify"](destination, trust, expected_manifest=signed)
        else:
            stage.rename(destination)
            pair_storage.sync_directory(pending)
        return digest
