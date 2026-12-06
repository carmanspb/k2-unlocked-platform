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
from service_package import service_digest


def configure(target, args):
    configure_platform(target, args.services_package)
    compiler = install_helpers(target, args.cc)
    return {'build_profile': 'system', 'compiler': compiler,
            'platform_services_sha256': service_digest(args.services_package),
            'scope': 'K2 Unlocked Platform for firmware assembly.'}


def arguments(parser):
    parser.add_argument('--services-package', type=Path, required=True,
                        help='Pinned Platform Services Linux ARMv7 package')
    parser.add_argument('--cc', required=True, help='ARM Linux musl cross compiler')


if __name__ == '__main__':
    build_layer(__doc__, 'linux-base', 'k2-linux-base', 'platform', 'k2-base-system',
                configure, source_inputs(), arguments)
