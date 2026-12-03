#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Package the separately trusted stock installation launcher and verifier."""

import argparse
import io
from pathlib import Path
import tarfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def pack(verifier, archive):
    paths = {name: HERE / name for name in
             ("stock-first-install", "stock-dispatch", "first_install.py", "maintenance_storage.py",
              "stock_dispatch.py", "stock_install_guard.py", "stock_qualification.py", "stock_signature.py",
              "update_boot.py", "update_download.py")}
    paths.update({name: ROOT / "shared" / name for name in
                  ("baseline.py", "pair_storage.py", "pair_transaction.py", "stock_helpers.py")})
    paths["workflow.py"] = ROOT / "platform/diagnostics/workflow.py"
    paths["boot-selection"] = ROOT / "platform/services/platform/boot-selection"
    paths["update_manifest.py"] = verifier
    sources = {}
    for name, path in paths.items():
        with path.open("rb") as source:
            data = source.read(256 * 1024 + 1)
        if not 0 < len(data) <= 256 * 1024:
            raise ValueError(f"Invalid first-install source size: {name}")
        compile(data, name, "exec")
        sources[name] = data
    with tarfile.open(archive, "x", format=tarfile.USTAR_FORMAT) as bundle:
        for name, data in sorted(sources.items()):
            entry = tarfile.TarInfo(name)
            entry.mode = 0o755 if name == "stock-first-install" else 0o644
            entry.size = len(data)
            bundle.addfile(entry, io.BytesIO(data))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verifier", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        pack(args.verifier, args.output)
    except (OSError, ValueError, SyntaxError, tarfile.TarError) as error:
        parser.exit(1, f"Stock installer helper packaging failed: {error}\n")


if __name__ == "__main__":
    main()
