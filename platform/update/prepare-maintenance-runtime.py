#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Select a minimal maintenance runtime from an assembled Platform rootfs."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess

TOOLS = ("bin/busybox", "usr/bin/python3", "usr/bin/openssl", "usr/bin/fw_printenv", "usr/bin/fw_setenv")
APPLETS = ("bin/sh", "bin/mount", "bin/switch_root", "bin/cat", "bin/sleep", "sbin/reboot")
CONFIG = "etc/k2-unlocked/fw_env.config"
OMIT_DIRS = {"site-packages", "__pycache__", "test", "tests", "ensurepip", "idlelib", "tkinter",
             "asyncio", "concurrent", "ctypes", "curses", "dbm", "email", "http", "multiprocessing",
             "pydoc_data", "sqlite3", "turtle", "unittest", "urllib", "venv", "xml", "xmlrpc"}
NATIVE_EXTENSIONS = {
    "_bisect", "_blake2", "_bz2", "_decimal", "_hashlib", "_json", "_lzma", "_md5", "_posixsubprocess",
    "_random", "_sha1", "_sha2", "_sha3", "_socket", "_ssl", "_struct", "array", "binascii", "fcntl",
    "math", "mmap", "select", "unicodedata", "zlib",
}


def runtime_copier(rootfs, output):
    copied = set()

    def copy(name):
        if name in copied:
            return
        source, target = rootfs / name, output / name
        if not source.parent.resolve().is_relative_to(rootfs) or not (source.is_file() or source.is_symlink()):
            raise ValueError(f"Missing or unsafe Platform runtime input: {name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        copied.add(name)
        if source.is_symlink():
            link = source.readlink()
            absolute = link.relative_to("/") if link.is_absolute() else Path(name).parent / link
            relative = Path(os.path.normpath(absolute))
            if not relative.parts or ".." in relative.parts:
                raise ValueError(f"Platform runtime link escapes rootfs: {name}")
            copy(relative.as_posix())
            target.symlink_to(os.path.relpath(relative, Path(name).parent))
            return
        shutil.copyfile(source, target)
        target.chmod(source.stat().st_mode & 0o777)
        with source.open("rb") as stream:
            if stream.read(4) != b"\x7fELF":
                return
        description = subprocess.check_output(["readelf", "-W", "-l", "-d", source], text=True, timeout=10)
        loader = re.search(r"Requesting program interpreter: (/[^\]]+)", description)
        if loader:
            copy(loader.group(1).lstrip("/"))
        for library in re.findall(r"\(NEEDED\).*?\[([^\]/]+)\]", description):
            for prefix in ("lib", "usr/lib"):
                dependency = f"{prefix}/{library}"
                candidate = rootfs / dependency
                if candidate.is_file() or candidate.is_symlink():
                    copy(dependency)
                    break
            else:
                raise ValueError(f"Missing dependency {library} for {name}")
    return copy


def prepare(rootfs, output):
    rootfs = rootfs.resolve(strict=True)
    output.mkdir(mode=0o755)
    copy = runtime_copier(rootfs, output)
    for name in (*TOOLS, CONFIG):
        copy(name)
    versions = sorted((rootfs / "usr/lib").glob("python3.*"))
    if len(versions) != 1 or not versions[0].is_dir() or versions[0].is_symlink():
        raise ValueError("Expected one installed Python standard library")
    standard = versions[0]
    pillow = standard / "site-packages/PIL"
    if not (pillow / "__init__.py").is_file() or pillow.is_symlink():
        raise ValueError("Missing Platform Pillow package")
    for base in (standard, pillow):
        for folder, directories, files in os.walk(base):
            directories[:] = sorted(set(directories) - OMIT_DIRS)
            for filename in sorted(files):
                if Path(folder).name == "lib-dynload" and filename.split(".")[0] not in NATIVE_EXTENSIONS:
                    continue
                if not filename.endswith((".pyc", ".pyo", ".a")):
                    copy((Path(folder) / filename).relative_to(rootfs).as_posix())
    for name in APPLETS:
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(os.path.relpath("bin/busybox", Path(name).parent))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rootfs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        prepare(args.rootfs, args.output)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Maintenance runtime preparation failed: {error}\n")


if __name__ == "__main__":
    main()
