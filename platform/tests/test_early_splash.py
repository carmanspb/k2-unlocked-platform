# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check early framebuffer painting without requiring printer hardware."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'platform/rootfs/profiles/system/native'

HARNESS = r'''
#define main splash_main
#include "early-splash.c"
#undef main
#include <stdlib.h>

int main(void) {
    struct fb_var_screeninfo var = {0};
    struct fb_fix_screeninfo fix = {0};
    var.xres = WIDTH;
    var.yres = HEIGHT;
    var.xres_virtual = WIDTH;
    var.yres_virtual = HEIGHT;
    var.bits_per_pixel = 32;
    var.red.offset = 16;
    var.red.length = 8;
    var.green.offset = 8;
    var.green.length = 8;
    var.blue.length = 8;
    fix.line_length = WIDTH * 4;
    if (!display_format(&var, &fix)) return 1;
    uint8_t *source = calloc(1, FRAME_BYTES);
    uint8_t *target = calloc(1, WIDTH * HEIGHT * 4);
    if (!source || !target) return 2;
    source[0] = 11;
    source[1] = 22;
    source[2] = 33;
    draw_frame(target, source, &var, &fix);
    if (target[0] != 33 || target[1] != 22 || target[2] != 11 || target[3] != 0) return 3;

    memset(target, 0, WIDTH * HEIGHT * 4);
    var.xres = HEIGHT;
    var.yres = WIDTH;
    var.xres_virtual = HEIGHT;
    var.yres_virtual = WIDTH;
    var.red.offset = 0;
    var.blue.offset = 16;
    fix.line_length = HEIGHT * 4;
    if (!display_format(&var, &fix)) return 4;
    draw_frame(target, source, &var, &fix);
    size_t offset = (HEIGHT - 1) * 4;
    if (target[offset] != 11 || target[offset + 1] != 22 || target[offset + 2] != 33) return 5;
    var.bits_per_pixel = 16;
    if (display_format(&var, &fix)) return 6;
    free(target);
    free(source);
    return 0;
}
'''


class EarlySplash(unittest.TestCase):
    def test_framebuffer_format_and_rotation(self):
        compiler = shutil.which('cc')
        if compiler is None:
            self.skipTest('C compiler unavailable')
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            (work / 'harness.c').write_text(HARNESS)
            binary = work / 'harness'
            subprocess.run([compiler, '-std=c11', '-Wall', '-Wextra', '-Werror',
                            '-I', str(SOURCE), str(work / 'harness.c'), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True)
