#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Pack the installed maintenance entry and its prepared ARM runtime tree."""

import argparse
import runpy
from pathlib import Path
import stat

HERE = Path(__file__).resolve().parent
CPIO = runpy.run_path(str(HERE.parents[1] / "compatibility-check/support/prepare-diagnostic.py"))["cpio"]
MAX_RUNTIME = 64 * 1024 * 1024
RUNTIME_ROOTS = {"bin", "etc", "lib", "sbin", "usr"}
HELPERS = "usr/libexec/k2-unlocked"


def artwork_files():
    assets = HERE.parents[1] / "compatibility-check/assets"
    return {name: assets / name for name in ("splash.png", "NotoSans-Regular.ttf", "Noto-LICENSE")}


def maintenance_files(runtime, verifier, trust, boot_template):
    files = {f"{HELPERS}/boot-arguments": (HERE / "boot-arguments", 0o644),
             "init": (HERE / "init", 0o755)}
    required = {"bin/sh", "bin/mount", "bin/switch_root", "bin/cat", "bin/sleep"}
    if not (verifier is None and trust is None and boot_template is None
            or verifier is not None and trust is not None and boot_template is not None):
        raise ValueError("Supply the trusted verifier, public key and qualified boot template together")
    if verifier is None:
        required.add(f"{HELPERS}/maintenance-entry")
    else:
        key = trust.read_bytes()
        if not key.startswith(b"-----BEGIN PUBLIC KEY-----\n") or len(key) > 4096:
            raise ValueError("Expected a public verification key")
        required.update(("sbin/reboot", "usr/bin/python3", "usr/bin/openssl", "usr/bin/fw_printenv",
                         "usr/bin/fw_setenv"))
        config = runtime / "etc/k2-unlocked/fw_env.config"
        if not config.is_file() or config.is_symlink():
            raise ValueError("Expected Platform boot environment configuration")
        for name, path in artwork_files().items():
            files[f"{HELPERS}/{name}"] = (path, 0o644)
        files.update({
            f"{HELPERS}/maintenance-entry": (HERE / "maintenance-entry", 0o755),
            f"{HELPERS}/maintenance-bootstrap.py": (HERE / "maintenance-bootstrap.py", 0o644),
            f"{HELPERS}/maintenance_storage.py": (HERE / "maintenance_storage.py", 0o644),
            f"{HELPERS}/maintenance_runtime.py": (HERE / "maintenance_runtime.py", 0o644),
            f"{HELPERS}/maintenance_screen.py": (HERE / "maintenance_screen.py", 0o644),
            f"{HELPERS}/update_boot.py": (HERE / "update_boot.py", 0o644),
            f"{HELPERS}/update_report.py": (HERE / "update_report.py", 0o644),
            f"{HELPERS}/pair_storage.py": (HERE.parents[1] / "shared/pair_storage.py", 0o644),
            f"{HELPERS}/pair_transaction.py": (HERE.parents[1] / "shared/pair_transaction.py", 0o644),
            f"{HELPERS}/boot-selection": (HERE.parents[1] / "platform/update/boot-selection", 0o755),
            f"{HELPERS}/update_manifest.py": (verifier, 0o644),
            "etc/k2-unlocked/update-trust.pem": (trust, 0o644),
            "etc/k2-unlocked/boot-argument-template": (boot_template, 0o644),
        })
    return files, required


def runtime_entries(runtime, files, required, trust):
    entries = []
    size = 0
    names = set()
    included = set()
    for path in sorted(runtime.rglob("*")):
        name = path.relative_to(runtime).as_posix()
        if (name.split("/")[0] not in RUNTIME_ROOTS or name in files
                or stat.S_ISLNK(path.lstat().st_mode)
                and any(item.startswith(name + "/") for item in files)):
            raise ValueError(f"Unexpected maintenance runtime path: {name}")
        info = path.lstat()
        mode = stat.S_IMODE(info.st_mode) & 0o777
        if stat.S_ISDIR(info.st_mode):
            entry = (name, stat.S_IFDIR | mode, b"", 0, 0)
        elif stat.S_ISLNK(info.st_mode):
            target = path.resolve(strict=False)
            if not target.is_relative_to(runtime.resolve()):
                raise ValueError(f"Maintenance link escapes runtime: {name}")
            entry = (name, stat.S_IFLNK | mode, str(path.readlink()).encode(), 0, 0)
        elif stat.S_ISREG(info.st_mode):
            size += info.st_size
            if size > MAX_RUNTIME:
                raise ValueError("Maintenance runtime exceeds the RAM budget")
            entry = (name, stat.S_IFREG | mode, path.read_bytes(), 0, 0)
        else:
            raise ValueError(f"Unsupported maintenance runtime file: {name}")
        if name in required:
            executable = path.stat()
            if stat.S_ISREG(executable.st_mode) and executable.st_mode & 0o111:
                names.add(name)
        entries.append(entry)
        included.add(name)
    if names != required:
        raise ValueError("Maintenance runtime is missing required executables")
    if trust is not None and "etc/k2-unlocked/fw_env.config" not in included:
        raise ValueError("Boot environment configuration must be inside the runtime tree")
    if trust is not None and not any(name.endswith("/site-packages/PIL/__init__.py") for name in included):
        raise ValueError("Trusted maintenance runtime requires Pillow for the local display")
    return entries


def pack(runtime, destination, verifier=None, trust=None, boot_template=None):
    if not runtime.is_dir() or runtime.is_symlink():
        raise ValueError("Expected a prepared maintenance runtime directory")
    files, required = maintenance_files(runtime, verifier, trust, boot_template)
    entries = runtime_entries(runtime, files, required, trust)
    entries += [(name, stat.S_IFDIR | 0o755, b"", 0, 0)
                for name in ("dev", "proc", "sys", "run", "newroot")]
    if trust is not None:
        entries.append(("tmp", stat.S_IFDIR | 0o1777, b"", 0, 0))
        for name in ("etc", "etc/k2-unlocked", "usr/libexec", HELPERS):
            if not (runtime / name).is_dir():
                entries.append((name, stat.S_IFDIR | 0o755, b"", 0, 0))
    entries.append(("dev/console", stat.S_IFCHR | 0o600, b"", 5, 1))
    entries += [(name, stat.S_IFREG | mode, source.read_bytes(), 0, 0)
                for name, (source, mode) in files.items()]
    with destination.open("xb") as stream:
        stream.write(CPIO(sorted(entries)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verifier", type=Path, help="Pin the installed manifest verifier")
    parser.add_argument("--trust", type=Path, help="Embed the installed release public key")
    parser.add_argument("--boot-template", type=Path, help="Embed the reviewed stock U-Boot argument template")
    args = parser.parse_args()
    try:
        pack(args.runtime, args.output, args.verifier, args.trust, args.boot_template)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Maintenance initramfs failed: {error}\n")


if __name__ == "__main__":
    main()
