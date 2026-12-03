# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Convert the bundled still to fixed RGB bytes; no target image decoder needed."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INPUTS = ('compatibility-check/assets/splash.png',
          'compatibility-check/runtime/diagnostic/screen-ui.h',
          'compatibility-check/support/screen-assets.py',
          'compatibility-check/runtime/diagnostic/screen-font.h',
          'compatibility-check/assets/NotoSans-Regular.ttf',
          'compatibility-check/assets/Noto-LICENSE',
          'compatibility-check/developer/screen-font.py',
          'compatibility-check/runtime/minimal-linux/screen-status')


def pixels():
    from PIL import Image
    with Image.open(ROOT / INPUTS[0]) as image:
        if image.format != 'PNG' or image.size != (800, 480) or image.mode != 'RGB' or image.info:
            raise ValueError('Expected the metadata-free 800x480 RGB splash still')
        return image.tobytes()


def install(tree, common):
    target = common.safe_target(tree, 'usr/share/k2-unlocked/kernel-test/splash.rgb')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(pixels())
    target.chmod(0o644)
    license_file = common.safe_target(tree, 'usr/share/licenses/k2-kernel-test/Noto-LICENSE')
    license_file.parent.mkdir(parents=True, exist_ok=True)
    license_file.write_bytes((ROOT / 'compatibility-check/assets/Noto-LICENSE').read_bytes())
    license_file.chmod(0o644)
