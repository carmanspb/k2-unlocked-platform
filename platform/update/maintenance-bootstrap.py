# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Authenticate incoming maintenance code before executing it from RAM."""

import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
UDISK = Path("/mnt/UDISK")
TRUST = Path("/etc/k2-unlocked/update-trust.pem")
RUNNER_FILES = {"maintenance_main.py", "maintenance_transaction.py"}
MAX_RUNNER = 4 * 1024 * 1024
REQUEST_FIELDS = {"schema", "manifest_sha256", "from_version", "version", "slot", "backup_sha256"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def private_path(path, *, directory=False):
    info = path.lstat()
    require((stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & 0o022, f"Unsafe maintenance path: {path.name}")


def decode_runner(data):
    """Accept only the flat, regular-file newc runner format."""
    require(0 < len(data) <= MAX_RUNNER, "Maintenance runner exceeds its RAM budget")
    files = {}
    cursor = 0
    while cursor + 110 <= len(data):
        header = data[cursor:cursor + 110]
        require(header[:6] == b"070701" and re.fullmatch(rb"[0-9a-fA-F]{104}", header[6:]),
                "Invalid newc archive header")
        mode = int(header[14:22], 16)
        links = int(header[38:46], 16)
        length = int(header[54:62], 16)
        namesize = int(header[94:102], 16)
        require(1 < namesize <= 64 and cursor + 110 + namesize <= len(data),
                "Invalid newc filename length")
        name = data[cursor + 110:cursor + 110 + namesize]
        require(name.endswith(b"\0"), "Unterminated newc filename")
        name = name[:-1].decode("ascii")
        offset = (cursor + 110 + namesize + 3) & ~3
        end = offset + length
        require(end <= len(data), "Truncated maintenance runner")
        if name == "TRAILER!!!":
            require(not length and not any(data[offset:]) and set(files) == RUNNER_FILES,
                    "Incomplete maintenance runner")
            return files
        require(name in RUNNER_FILES and name not in files and stat.S_ISREG(mode)
                and not mode & 0o7000 and links == 1 and length > 0,
                "Unexpected maintenance runner member")
        files[name] = data[offset:end]
        cursor = (end + 3) & ~3
    raise ValueError("Missing maintenance runner trailer")


def mount_udisk():
    device = Path("/dev/mmcblk0p14")
    info = device.lstat()
    require(stat.S_ISBLK(info.st_mode) and info.st_rdev == os.makedev(179, 14),
            "Unexpected UDISK device")
    event = Path("/sys/class/block/mmcblk0p14/uevent").read_text().splitlines()
    require("PARTNAME=UDISK" in event, "Expected the factory UDISK label")
    UDISK.mkdir(parents=True, exist_ok=True)
    private_path(UDISK.parent, directory=True)
    private_path(UDISK, directory=True)
    require(not UDISK.is_mount(), "UDISK mountpoint is already in use")
    subprocess.run(["/bin/mount", "-t", "ext4", "-o", "rw,nodev,nosuid,noexec", device, UDISK],
                   check=True, timeout=15)


def load_request(update, bounded):
    for directory in (update.parent, update, update / "pending"):
        private_path(directory, directory=True)
    request_path = update / "request.json"
    private_path(request_path)
    request = json.loads(bounded(request_path, 8192))
    require(isinstance(request, dict) and set(request) == REQUEST_FIELDS
            and type(request["schema"]) is int and request["schema"] == 1,
            "Invalid maintenance request")
    for name in ("manifest_sha256", "backup_sha256"):
        require(isinstance(request[name], str) and re.fullmatch(r"[0-9a-f]{64}", request[name]),
                "Invalid request digest")
    require(request["slot"] in ("A", "B"), "Invalid requested slot")
    for name in ("from_version", "version"):
        require(isinstance(request[name], str) and 0 < len(request[name]) <= 128,
                "Invalid request version")
    return request


def authenticate(update, trust, verifier):
    request = load_request(update, verifier["bounded"])
    package = update / "pending" / request["manifest_sha256"]
    private_path(package, directory=True)
    private_path(trust)
    manifest_bytes = verifier["bounded"](package / "update-manifest.json", verifier["MAX_MANIFEST"])
    require(hashlib.sha256(manifest_bytes).hexdigest() == request["manifest_sha256"],
            "Staged installer differs from the approved request")
    manifest = verifier["verify"](package, trust, expected_manifest=manifest_bytes)
    require(manifest["version"] == request["version"] and request["from_version"] in manifest["supported_from"],
            "Staged installer version differs from the request")
    data = verifier["bounded"](package / "maintenance.cpio", MAX_RUNNER)
    require({"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
            == manifest["payloads"]["maintenance.cpio"], "Maintenance runner changed after verification")
    return request, package, decode_runner(data)


def main():
    require(os.geteuid() == 0, "Maintenance requires root")
    mount_udisk()
    sys.path.append(str(HERE))
    from update_boot import UpdateBoot, boot_template

    update = UDISK / ".k2-unlocked/update"
    stage = "boot-request"
    slot = None
    try:
        slot = maintenance_slot(Path("/proc/cmdline").read_text())
        UpdateBoot(update, boot_template()).reconcile(slot, "maintenance")
        stage = "authenticate-installer"
        verifier = runpy.run_path(str(HERE / "update_manifest.py"))
        request, package, files = authenticate(update, TRUST, verifier)
        require(request["slot"] == slot, "Approved slot differs from the maintenance boot slot")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        report_bootstrap_failure(update, stage, slot)
        raise
    with tempfile.TemporaryDirectory(prefix="k2-maintenance-", dir="/run") as workspace:
        root = Path(workspace)
        for name, data in files.items():
            (root / name).write_bytes(data)
        sys.path.append(str(root))
        try:
            runner = runpy.run_path(str(root / "maintenance_main.py"))
            require(callable(runner.get("apply")), "Signed maintenance runner has no apply entry point")
        except (OSError, ValueError, ImportError, SyntaxError):
            report_bootstrap_failure(update, "load-runner", slot)
            raise
        runner["apply"](request, package, TRUST)


def report_bootstrap_failure(update, stage, booted_slot):
    destination = None
    next_slot = None
    try:
        from update_report import failure_report
        verifier = runpy.run_path(str(HERE / "update_manifest.py"))
        request = load_request(update, verifier["bounded"])
        try:
            backend = runpy.run_path(str(HERE / "boot-selection"))
            backend["verify_devices"]()
            next_slot = backend["selected"](backend["environment"]())
        except (OSError, ValueError):
            pass
        checks = {"maintenance-boot-arguments": "passed" if booted_slot else "failed", stage: "failed"}
        if stage == "load-runner":
            checks["authenticate-installer"] = "passed"
        destination = failure_report(update, request["manifest_sha256"], request["from_version"],
                                     request["version"], stage, False, next_slot, checks)
        print(f"Failure details saved in {destination}", file=sys.stderr)
    except (OSError, ValueError, KeyError, ImportError) as error:
        print(f"K2 maintenance could not save a support report: {error}", file=sys.stderr)
    from maintenance_screen import show
    show("failed", installed_slot=booted_slot, next_slot=next_slot, report=destination, reason=stage)


def maintenance_slot(cmdline):
    args = cmdline.split()
    roots = [arg for arg in args if arg.startswith("root=")]
    slots = {"root=/dev/mmcblk0p6": "A", "root=/dev/mmcblk0p7": "B"}
    require(len(roots) == 1 and roots[0] in slots
            and [arg for arg in args if arg.startswith("k2_maintenance=")] == ["k2_maintenance=1"],
            "Invalid maintenance boot arguments")
    return slots[roots[0]]


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, ImportError, SyntaxError, subprocess.SubprocessError) as error:
        print(f"K2 maintenance bootstrap stopped: {error}", file=sys.stderr)
        sys.exit(1)
