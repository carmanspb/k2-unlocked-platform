#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Build the incoming maintenance payload for the distribution signer."""

import argparse
from pathlib import Path
import runpy
import stat

HERE = Path(__file__).resolve().parent


def pack(transaction, output):
    bootstrap = runpy.run_path(str(HERE / "maintenance-bootstrap.py"))
    cpio = runpy.run_path(str(HERE / "pack-maintenance-initramfs.py"))["CPIO"]
    sources = {"maintenance_main.py": HERE / "maintenance_main.py",
               "maintenance_transaction.py": transaction}
    members = []
    for name, source in sorted(sources.items()):
        with source.open("rb") as stream:
            data = stream.read(bootstrap["MAX_RUNNER"] + 1)
        if not data or len(data) > bootstrap["MAX_RUNNER"]:
            raise ValueError(f"Invalid maintenance source size: {name}")
        compile(data, name, "exec")
        members.append((name, stat.S_IFREG | 0o644, data, 0, 0))
    archive = cpio(members)
    bootstrap["decode_runner"](archive)
    with output.open("xb") as stream:
        stream.write(archive)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transaction", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        pack(args.transaction, args.output)
    except (OSError, ValueError, SyntaxError) as error:
        parser.exit(1, f"Maintenance runner packaging failed: {error}\n")


if __name__ == "__main__":
    main()
