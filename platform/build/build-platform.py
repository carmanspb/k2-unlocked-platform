#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Prepare the Linux base rootfs for downstream firmware assembly."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
from derive_rootfs import build_layer
from platform_services import configure_platform, install_helpers, source_inputs
from rootfs_layers import release_version


def configure(target, args):
    release = target / 'usr/lib/os-release'
    lines = release.read_text().splitlines()
    stamp = f'K2_PLATFORM_VERSION="{release_version()}"'
    existing = [line for line in lines if line.startswith('K2_PLATFORM_VERSION=')]
    if existing and existing != [stamp]:
        raise ValueError('Linux base has a conflicting Platform version stamp')
    configure_platform(target)
    if not existing:
        lines.append(stamp)
    release.write_text('\n'.join(lines) + '\n')
    compiler = install_helpers(target, args.cc)
    return {'build_profile': 'system', 'compiler': compiler,
            'scope': 'K2 Unlocked Platform for firmware assembly.'}


def arguments(parser):
    parser.add_argument('--cc', required=True, help='ARM Linux musl cross compiler')


if __name__ == '__main__':
    build_layer(__doc__, 'linux-base', 'k2-linux-base', 'platform', 'k2-base-system',
                configure, source_inputs(), arguments)
