#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Add boot, networking and SSH services to the Alpine rootfs."""
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
from derive_rootfs import build_layer
from rootfs_layers import ROOT
from linux_layout import configure_linux, enable_services

SOURCE = ROOT / 'platform/services/linux-base'


def configure(target, _args):
    configure_linux(target)
    libexec = target / 'usr/libexec/k2-unlocked'
    libexec.mkdir(parents=True, exist_ok=True)
    services = ('k2-minimal-storage', 'k2-minimal-ssh')
    for prefix, names in ((target / 'etc/init.d', services),
                          (libexec, ('minimal-storage', 'minimal-ssh'))):
        for name in names:
            destination = prefix / name
            shutil.copyfile(SOURCE / name, destination)
            destination.chmod(0o755)
    enable_services(target, {'default': services})
    (target / 'etc/conf.d/networking').write_text(
        'rc_need="k2-minimal-storage"\ncfgfile="/run/k2-unlocked/interfaces"\n')
    return {'build_profile': 'linux-base', 'scope': 'Alpine with base boot, networking and SSH.'}


if __name__ == '__main__':
    build_layer(__doc__, 'alpine', 'k2-alpine', 'linux-base', 'k2-linux-base', configure, sorted(SOURCE.iterdir()))
