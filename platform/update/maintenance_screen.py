# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Show maintenance progress without starting the native touchscreen app."""

import fcntl
from functools import lru_cache
import mmap
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import textwrap
import threading
import time

HEADINGS = {"checking": "Checking compatibility", "preparing": "Preparing firmware",
            "writing": "Writing firmware", "verifying": "Verifying firmware",
            "restarting": "Restarting printer"}
REASONS = {"hardware": "Hardware check failed.",
           "boot-request": "The one-time boot request could not be verified.",
           "authenticate-installer": "The installer could not be authenticated.",
           "load-runner": "The maintenance program could not start.",
           "read-installed": "The installed firmware identity could not be verified.",
           "preflight": "A required upgrade check did not pass.",
           "config-backup": "Could not prepare the settings backup.",
           "calibration": "Could not preserve printer calibration.",
           "config-reset": "Firmware verified. Could not reset settings.",
           "select-fallback": "The fallback boot slot could not be verified.",
           "write-boot": "The kernel write or readback failed.",
           "write-rootfs": "The root filesystem write or readback failed.",
           "arm-trial": "The one-time trial could not be prepared."}
FORMATS = {(16, 8, 0, 8, 8, 0, 0, 8, 0): "BGRX",
           (0, 8, 0, 8, 8, 0, 16, 8, 0): "RGBX"}


def asset(name):
    local = Path(__file__).with_name(name)
    if local.is_file():
        return local
    # Repository source path for host previews; both RAM packers include the assets.
    parents = Path(__file__).resolve().parents
    return parents[2] / "compatibility-check/assets" / name if len(parents) > 2 else local


@lru_cache(maxsize=1)
def artwork():
    from PIL import Image
    with Image.open(asset("splash.png")) as image:
        if image.size != (800, 480) or image.mode != "RGB":
            raise ValueError("Unexpected maintenance splash artwork")
        return image.copy()


@lru_cache(maxsize=4)
def font(size):
    from PIL import ImageFont
    return ImageFont.truetype(str(asset("NotoSans-Regular.ttf")), size)


def draw_activity(draw, foreground, fraction, animation):
    draw.rectangle((100, 386, 699, 390), fill="#373e48")
    if fraction is None:
        start = 100 + round(480 * abs(1 - (animation % 2)))
        draw.rectangle((start, 386, start + 119, 390), fill=foreground)
    elif fraction > 0:
        end = 100 + min(599, round(599 * fraction))
        draw.rectangle((100, 386, end, 390), fill=foreground)


def frame(stage, *, installed_slot=None, next_slot=None, report=None, reason=None,
          detail=None, fraction=None, animation=0.0):
    from PIL import ImageDraw

    image = artwork().copy()
    draw = ImageDraw.Draw(image)
    background = "#07090b"
    foreground = "#ebeef2"

    def label(text, y, size=24, *, bold=False, x=400):
        draw.text((x, y), text, font=font(size), anchor="mt", fill=foreground,
                  stroke_width=1 if bold else 0, stroke_fill=foreground)

    draw.rectangle((0, 320, 799, 479), fill=background)
    if stage != "failed":
        # Keep exact wordmark and printer illustration. Replace both tagline
        # lines with the upgrade heading, and show the current stage below.
        draw.rectangle((300, 190, 799, 319), fill=background)
        label("Firmware upgrade in progress", 222, 26, x=515)
        draw_activity(draw, foreground, fraction, animation)
        status = HEADINGS[stage] + (" · " + detail if detail else "")
        label(status, 420, 22)
        return image

    # In failure, replace both the wordmark and tagline area, leaving the
    # original printer illustration intact. Put only recovery details here.
    draw.rectangle((300, 100, 799, 319), fill=background)
    label("Firmware upgrade failed", 125, 31, bold=True, x=515)
    y = 179
    if reason in REASONS:
        for line in textwrap.wrap(REASONS[reason], 41, break_on_hyphens=False):
            label(line, y, 21, x=515)
            y += 26
        y += 12
    for line in ("Power-cycle the printer", "to exit maintenance."):
        label(line, y, 21, x=515)
        y += 26
    y += 15
    request = "Please report this issue on GitHub."
    if report:
        name = Path(report).name
        artifact = name if Path(name).suffix in (".zip", ".log", ".txt", ".json") else "update-report.zip"
        request = f"Please report this issue on GitHub and include {artifact} from UDISK."
    for line in textwrap.wrap(request, 42, break_on_hyphens=False):
        label(line, y, 18, x=515)
        y += 23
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


class ProgressDisplay:
    """Best-effort animation in a daemon; framebuffer delays never block storage."""

    def __init__(self):
        self.state = ("preparing", {})
        self.stop = threading.Event()
        self.thread = None
        self.final_state = None
        self.final_rendered = False

    def update(self, stage, **details):
        self.state = (stage, details)
        if self.thread is None:
            try:
                worker = threading.Thread(target=self._run, daemon=True)
                worker.start()
                self.thread = worker
            except Exception:
                return

    def _run(self):
        while True:
            stopping = self.stop.is_set()
            if stopping and self.final_state is None:
                return
            stage, details = self.final_state if stopping else self.state
            try:
                if stage == "failed":
                    show(stage, **details)
                else:
                    show(stage, animation=time.monotonic(), **details)
            except Exception:
                # The display is optional, including unexpected renderer errors.
                return
            if stopping:
                self.final_rendered = True
                return
            self.stop.wait(0.25)

    def transfer(self, payload, phase, done, total):
        name = {"rootfs.ext4": "System image", "boot.img": "Boot image"}[payload]
        if phase == "source":
            self.update("writing", detail="Checking " + name.lower())
        elif phase == "sync":
            self.update("writing", detail="Saving " + name.lower())
        else:
            stage = "writing" if phase == "write" else "verifying"
            self.update(stage, detail=f"{name} · {done * 100 // total}%", fraction=done / total)

    def finish(self, final_stage=None, **details):
        if final_stage is None and self.stop.is_set():
            return self.thread is None or not self.thread.is_alive()
        if final_stage is not None:
            self.final_state = (final_stage, details)
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout=0.5)
        if final_stage is not None:
            return self.final_rendered
        return self.thread is None or not self.thread.is_alive()


def show_failure_after_exit(parent, reason, report):
    # A temporarily blocked framebuffer worker must not paint an old progress
    # frame after the failure message. Wait for its Python process to exit.
    deadline = time.monotonic() + 5
    while os.getppid() == parent and time.monotonic() < deadline:
        time.sleep(0.05)
    if os.getppid() != parent:
        show("failed", reason=reason, report=report or None)


def defer_failure(reason, report):
    # On failure the RAM Python exits and firmware-init synchronizes storage
    # before entering its existing halt loop. A daemon thread would disappear
    # with Python; an independent best-effort draw can survive that exit.
    command = ("import sys; from maintenance_screen import show_failure_after_exit; "
               "show_failure_after_exit(int(sys.argv[1]), sys.argv[2], sys.argv[3])")
    try:
        subprocess.Popen([sys.executable, "-EBs", "-c", command, str(os.getpid()),
                          reason, report or ""], cwd=Path(__file__).resolve().parent,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception:
        pass
