#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Configure the packaged OpenRC services in the Alpine rootfs."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / 'support'))
from derive_rootfs import build_layer
from linux_layout import BEEPER_DEVICE_HOOK, NETWORK_READY_HOOK, SERIAL_DEVICE_HOOK, VIDEO_DEVICE_HOOK, WIFI_READY_HOOK, configure_linux, verify_timezone

LAYOUT = Path(__file__).resolve().parent / 'support/linux_layout.py'


def configure(target, _args):
    configure_linux(target)
    verify_timezone(target)
    return {'build_profile': 'linux-base', 'scope': 'Alpine with packaged OpenRC boot services.'}


if __name__ == '__main__':
    build_layer(__doc__, 'alpine', 'k2-alpine', 'linux-base', 'k2-linux-base', configure, (LAYOUT, WIFI_READY_HOOK, NETWORK_READY_HOOK, SERIAL_DEVICE_HOOK, VIDEO_DEVICE_HOOK, BEEPER_DEVICE_HOOK))
