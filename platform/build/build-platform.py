#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Add K2 startup and update integration to the Linux base rootfs."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
from derive_rootfs import build_layer
from platform_services import configure_platform, install_helpers, source_inputs


def configure(target, args):
    # Accept older Linux base archives that still contain these wrappers.
    for name in ('k2-minimal-storage', 'k2-minimal-ssh'):
        (target / 'etc/runlevels/default' / name).unlink(missing_ok=True)
        (target / 'etc/init.d' / name).unlink(missing_ok=True)
    for name in ('minimal-storage', 'minimal-ssh'):
        (target / 'usr/libexec/k2-unlocked' / name).unlink(missing_ok=True)
    configure_platform(target)
    compiler = install_helpers(target, args.cc)
    return {'build_profile': 'system', 'compiler': compiler,
            'scope': 'K2 Unlocked Platform for firmware assembly.'}


def arguments(parser):
    parser.add_argument('--cc', required=True, help='ARM Linux musl cross compiler')


if __name__ == '__main__':
    build_layer(__doc__, 'linux-base', 'k2-linux-base', 'platform', 'k2-base-system',
                configure, source_inputs(), arguments)
