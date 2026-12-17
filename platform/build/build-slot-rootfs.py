#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Package an assembled rootfs tar into the experimental SquashFS slot layout."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
from slot_rootfs import build_slot_rootfs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rootfs-tar', type=Path, required=True)
    parser.add_argument('--upper-tar', type=Path, help='Preinstalled overlay archive with upper/ and work/')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cc', required=True, help='ARM Linux musl cross compiler')
    args = parser.parse_args()
    try:
        print(json.dumps(build_slot_rootfs(args.rootfs_tar, args.output, args.cc, args.upper_tar)))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'Slot image build failed: {error}\n')


if __name__ == '__main__':
    main()
