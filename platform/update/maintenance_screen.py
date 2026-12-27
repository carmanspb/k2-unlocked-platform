# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Show maintenance progress without starting the native touchscreen app."""

import fcntl
import mmap
import os
from pathlib import Path
import stat
import struct
import textwrap

HEADINGS = {"checking": "Checking the kernel", "preparing": "Preparing firmware upgrade",
            "writing": "Writing firmware", "verifying": "Verifying firmware"}
REASONS = {"hardware": "Hardware check failed. See K2-update-report.txt on UDISK.",
           "boot-request": "The one-time boot request could not be verified.",
           "authenticate-installer": "The installer could not be authenticated.",
           "load-runner": "The maintenance program could not start.",
           "read-installed": "The installed firmware identity could not be verified.",
           "preflight": "A required update check did not pass.",
           "config-backup": "Could not prepare the settings backup.",
           "calibration": "Could not preserve printer calibration.",
           "config-reset": "Firmware verified. Could not reset settings.",
           "select-fallback": "The fallback boot slot could not be verified.",
           "write-boot": "The kernel write or readback failed.",
           "write-rootfs": "The root filesystem write or readback failed.",
           "arm-trial": "The one-time trial could not be prepared."}
FORMATS = {(16, 8, 0, 8, 8, 0, 0, 8, 0): "BGRX",
           (0, 8, 0, 8, 8, 0, 16, 8, 0): "RGBX"}


def frame(stage, *, installed_slot=None, next_slot=None, report=None, reason=None):
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (800, 480), "#090b0d")
    draw = ImageDraw.Draw(image)

    def label(text, y, size, colour="#f2f4f7"):
        draw.text((400, y), text, font=ImageFont.load_default(size=size), anchor="mt", fill=colour)

    if stage != "failed":
        label("K2 Unlocked", 122, 42)
        label(HEADINGS[stage], 205, 27)
        draw.rounded_rectangle((112, 307, 688, 314), radius=3, fill="#373e48")
        return image

    draw.ellipse((365, 52, 435, 122), fill="#aa3044")
    label("!", 62, 42)
    stock = next_slot in ("A", "B") and installed_slot in ("A", "B") and next_slot != installed_slot
    label("K2 Unlocked update failed" if stock else "K2 Unlocked update stopped", 151, 32)
    if stock:
        label("Power-cycle the printer to return to Creality.", 223, 21)
    elif next_slot is not None and next_slot == installed_slot:
        label("Power-cycle the printer to return to your previous K2 Unlocked version.", 223, 19)
    else:
        label("Power-cycle the printer to exit maintenance.", 223, 21)
    if reason in REASONS:
        label(REASONS[reason], 260, 19)
    if report:
        label("Failure details saved in", 307, 21, "#c3cbd5")
        for index, line in enumerate(textwrap.wrap(str(report), 64, break_on_hyphens=False)[:3]):
            label(line, 342 + index * 23, 17, "#c3cbd5")
    return image


def show(stage, **details):
    """Display is optional. Failure here cannot change the update decision."""
    try:
        descriptor = os.open("/dev/fb0", os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb+", buffering=0) as fb:
            device = os.fstat(fb.fileno())
            if not stat.S_ISCHR(device.st_mode) or device.st_rdev != os.makedev(29, 0):
                return
            info = bytearray(160)
            fcntl.ioctl(fb, 0x4600, info)
            values = struct.unpack("=40I", info)
            width, height, virtual_width, virtual_height, x, y, bpp, grayscale = values[:8]
            pixel_format = FORMATS.get(values[8:17])
            if ((width, height) not in ((480, 800), (800, 480)) or bpp != 32 or grayscale
                    or values[20] or not pixel_format):
                return
            stride = int(Path("/sys/class/graphics/fb0/stride").read_text())
            if x + width > virtual_width or y + height > virtual_height or not 4 * (x + width) <= stride <= 16384 or y > 1600:
                return
            image = frame(stage, **details)
            if width == 480:
                from PIL import Image
                image = image.transpose(Image.Transpose.ROTATE_270)
            pixels = image.tobytes("raw", pixel_format)
            row_bytes = 4 * width
            offset = y * stride + x * 4
            with mmap.mmap(fb.fileno(), offset + (height - 1) * stride + row_bytes,
                           flags=mmap.MAP_SHARED) as memory:
                for row in range(height):
                    start = offset + row * stride
                    memory[start:start + row_bytes] = pixels[row * row_bytes:(row + 1) * row_bytes]
    except (OSError, ValueError, ImportError):
        return
