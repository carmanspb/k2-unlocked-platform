# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the real K2 SPI and patched sun4i lifecycle with a GPIO/event trace."""
import ctypes
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
DRIVER = ROOT / 'kernel/drivers'


def function(source, name):
    return re.search(r'^(?:static )?(?:bool|void|int) ' + name + r'\(.*?\n}',
                     source, re.M | re.S).group()


class SpiOpenFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        path = Path(cls.temp.name)
        panel = (DRIVER / 'k2-panel.c').read_text()
        patch = (ROOT / 'kernel/patches/6.18.66/0021-drm-sun4i-k2-spi-open-flow.patch').read_text()
        patched = '\n'.join(line[1:] for line in patch.splitlines()
                            if line.startswith((' ', '+')) and not line.startswith('+++'))
        panel_functions = '\n'.join(function(panel, name) for name in (
            'k2_rgb_lines_prepare', 'k2_spi_prepare', 'k2_nv3049_reset', 'k2_tjc_reset',
            'k2_panel_reset_and_select', 'k2_panel_prepare', 'k2_panel_enable',
            'k2_panel_disable', 'k2_panel_unprepare'))
        native = '\n'.join(function(patched, name) for name in (
            'sun4i_rgb_encoder_enable', 'sun4i_rgb_encoder_disable',
            'sun4i_rgb_prepare_before_tcon', 'sun4i_crtc_atomic_enable'))
        harness = path / 'trace.c'
        harness.write_text(PREFIX + panel_functions + PANEL_CORE +
                           function(panel, 'k2_panel_uses_spi_open_flow') + native + SUFFIX)
        library = path / 'trace.so'
        subprocess.run(['cc', '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror',
                        '-Wno-unused-parameter', '-I', str(DRIVER), str(harness),
                        '-o', str(library)], check=True, capture_output=True)
        cls.lib = ctypes.CDLL(str(library))
        cls.lib.run.argtypes = [ctypes.c_int] * 3
        cls.lib.trace.restype = ctypes.c_char_p

    def run_flow(self, profile, fail=0, repeat=0):
        self.lib.run(profile, fail, repeat)
        return self.lib.trace().decode()

    def test_all_spi_profiles_initialize_then_scanout_then_backlight(self):
        for profile in range(1, 5):
            with self.subTest(profile=profile):
                trace = self.run_flow(profile)
                self.assertIn('200ms;tcon=1;vblank=1;150ms;panel-enabled;backlight=1;', trace)
                self.assertEqual(trace.split(';').count('prepare'), 1)
                self.assertEqual(trace.split(';').count('unprepare'), 1)
                self.assertEqual(trace.count('backlight=1;'), 1)
                self.assertIn('backlight=0;cmd28;unprepare;cmd10;120ms;set1=0;power=0;', trace)
                # LC retains existing reset/serial order; the others configure
                # the serial GPIOs after completion of the hardware reset.
                if profile == 2:
                    self.assertIn('dir3=1;dir4=1;dir5=1;50ms;set1=0;', trace)
                else:
                    self.assertIn('50ms;set1=0;50ms;set1=1;180ms;dir5=1;dir4=1;dir3=1;5ms;', trace)

    def test_failed_prepare_does_not_retry_or_turn_on_backlight(self):
        trace = self.run_flow(4, fail=3)
        self.assertIn('dir3=1;set1=0;power=0;prepare-failed;tcon=1;vblank=1;', trace)
        self.assertNotIn('backlight=', trace)
        self.assertNotIn('cmd', trace)
        self.assertNotIn('unprepare;', trace)
        self.assertEqual(trace.count('prepare;'), 1)
        trace = self.run_flow(4, fail=3, repeat=1)
        self.assertIn('prepare-failed;tcon=1;vblank=1;', trace)
        self.assertIn('200ms;tcon=1;vblank=1;150ms;panel-enabled;backlight=1;', trace)
        self.assertEqual(trace.count('backlight=1;'), 1)

    def test_existing_gc9503_and_foreign_panels_keep_existing_order(self):
        for profile in (0, 5, 6):  # normal GC9503, diagnostic stock RGB, unrelated panel
            with self.subTest(profile=profile):
                trace = self.run_flow(profile)
                self.assertTrue(trace.startswith('tcon=1;vblank=1;prepare;'), trace)
                self.assertNotIn('200ms;tcon=1;', trace)
        self.assertEqual(self.run_flow(7), 'tcon=1;vblank=1;')  # unrelated encoder
        self.assertEqual(self.run_flow(8), 'tcon=1;vblank=1;')  # RGB bridge, no panel

    def test_two_complete_cycles_and_already_prepared_guard(self):
        trace = self.run_flow(1, repeat=1)
        expected = '200ms;tcon=1;vblank=1;150ms;panel-enabled;backlight=1;'
        self.assertEqual(trace.count(expected), 2)
        self.assertEqual(trace.count('backlight=0;'), 2)
        self.assertEqual(trace.count('power=1;'), 2)
        self.assertEqual(trace.count('power=0;'), 2)
        # The early prepare callback must not initialize an already-prepared panel.
        self.assertEqual(self.run_flow(3, repeat=2).count('power=1;'), 1)


PREFIX = r'''
#include <stdbool.h>
#include <stdio.h>
#include <stdarg.h>
#include <string.h>
#include <errno.h>
#include <stddef.h>
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define DRM_DEBUG_DRIVER(...) ((void)0)
#include "panel-data.h"
#include "k2-st7701.h"
#include "k2-nv3049.h"
struct gpio_desc { int id; };
struct k2_panel {
    bool dsi, powered, stock_rgb, nv3049;
    int supplies[2], supply_count;
    void *dev;
    struct gpio_desc *reset, *secondary_reset, *cs, *scl, *sda, *aux;
    const struct k2_spi_profile *spi;
};
struct drm_panel_funcs { int kind; };
struct drm_panel { struct k2_panel *ctx; const struct drm_panel_funcs *funcs; bool prepared, enabled; };
static const struct drm_panel_funcs k2_panel_funcs = {1}, foreign_panel_funcs = {2};
struct drm_encoder_helper_funcs { int kind; };
static const struct drm_encoder_helper_funcs sun4i_rgb_enc_helper_funcs = {1}, other_encoder_funcs = {2};
struct drm_encoder { const struct drm_encoder_helper_funcs *helper_private; void *dev; };
struct sun4i_rgb { struct drm_encoder encoder; struct drm_panel *panel; };
struct drm_crtc { struct drm_encoder *encoder; };
struct sun4i_crtc { struct drm_crtc crtc; void *tcon; };
struct drm_atomic_state { int unused; };
static struct k2_panel *to_k2_panel(struct drm_panel *panel) { return panel->ctx; }
static struct sun4i_rgb *drm_encoder_to_sun4i_rgb(struct drm_encoder *encoder) {
    return (struct sun4i_rgb *)encoder;
}
static struct drm_encoder *sun4i_crtc_get_encoder(struct drm_crtc *crtc) { return crtc->encoder; }
static struct sun4i_crtc *drm_crtc_to_sun4i_crtc(struct drm_crtc *crtc) {
    return (struct sun4i_crtc *)crtc;
}
static char events[16384];
static unsigned int offset;
static int failure;
static void event(const char *format, ...) {
    va_list args;
    va_start(args, format);
    int n = vsnprintf(events + offset, sizeof(events) - offset, format, args);
    va_end(args);
    if (n > 0 && (unsigned)n < sizeof(events) - offset) offset += n;
}
static int gpiod_direction_output(struct gpio_desc *gpio, int value) {
    event("dir%d=%d;", gpio->id, value);
    return failure == gpio->id ? -EIO : 0;
}
static void gpiod_set_value_cansleep(struct gpio_desc *gpio, int value) {
    event("set%d=%d;", gpio->id, value);
}
static void msleep(unsigned int ms) { event("%ums;", ms); }
static void usleep_range(unsigned int us, unsigned int max) { msleep(us / 1000); }
static int regulator_bulk_enable(int n, int *supplies) { event("power=1;"); return 0; }
static int regulator_bulk_disable(int n, int *supplies) { event("power=0;"); return 0; }
static int k2_panel_write(struct k2_panel *ctx, const unsigned char *bytes, size_t count) {
    event("cmd%02x;", bytes[0]); return 0;
}
static int k2_panel_command(struct k2_panel *ctx, unsigned char command) {
    return k2_panel_write(ctx, &command, 1);
}
static void dev_info(void *dev, const char *fmt, ...) { event("panel-enabled;"); }
#define NV3049_ID "nv3049_mipi_tjc39_480_800"
static void drm_err(void *dev, const char *fmt, ...) { event("prepare-failed;"); }
static void sun4i_tcon_set_status(void *tcon, struct drm_encoder *encoder, bool enabled) {
    event("tcon=%d;", enabled);
}
static void drm_crtc_vblank_on(struct drm_crtc *crtc) { event("vblank=1;"); }
'''

PANEL_CORE = r'''
/* Model only the upstream DRM state/backlight wrappers around real callbacks. */
static void drm_panel_prepare(struct drm_panel *p) {
    if (!p->prepared) {
        event("prepare;");
        if (p->funcs != &k2_panel_funcs || !k2_panel_prepare(p)) p->prepared = true;
    }
}
static void drm_panel_enable(struct drm_panel *p) {
    if (!p->enabled && (p->funcs != &k2_panel_funcs || !k2_panel_enable(p))) {
        p->enabled = true; event("backlight=1;");
    }
}
static void drm_panel_disable(struct drm_panel *p) {
    if (p->enabled) {
        event("backlight=0;");
        if (p->funcs != &k2_panel_funcs || !k2_panel_disable(p)) p->enabled = false;
    }
}
static void drm_panel_unprepare(struct drm_panel *p) {
    if (p->prepared) {
        event("unprepare;");
        if (p->funcs != &k2_panel_funcs || !k2_panel_unprepare(p)) p->prepared = false;
    }
}
'''

SUFFIX = r'''
void run(int profile, int fail, int repeat) {
    static const char *ids[] = {
        "", "st7701_9bit_spi_tjc_480_800", "st7701_9bit_spi_tjc_lc_480_800",
        "st7701_9bit_spi_tjc_lc6_480_800", "st7701_9bit_spi_dc_480_800"
    };
    struct gpio_desc gpio[] = {{1}, {2}, {3}, {4}, {5}, {6}};
    struct k2_panel ctx = {
        .reset = &gpio[0], .cs = &gpio[2], .scl = &gpio[3], .sda = &gpio[4],
        .aux = &gpio[5], .stock_rgb = profile == 5,
        .spi = profile >= 1 && profile <= 4 ? k2_find_spi_panel(ids[profile]) : NULL,
    };
    struct drm_panel panel = { .ctx = &ctx, .funcs = profile == 6 ? &foreign_panel_funcs : &k2_panel_funcs };
    struct sun4i_rgb rgb = { .encoder = { .helper_private = profile == 7 ? &other_encoder_funcs : &sun4i_rgb_enc_helper_funcs },
                             .panel = profile == 8 ? NULL : &panel };
    struct sun4i_crtc crtc = { .crtc = { .encoder = &rgb.encoder } };
    offset = 0; events[0] = '\0'; failure = fail;
    for (int i = 0; i < (repeat == 1 ? 2 : 1); ++i) {
        sun4i_crtc_atomic_enable(&crtc.crtc, NULL);
        if (repeat == 2) sun4i_rgb_prepare_before_tcon(&rgb.encoder);
        if (profile != 7) {
            sun4i_rgb_encoder_enable(&rgb.encoder);
            sun4i_rgb_encoder_disable(&rgb.encoder);
        }
        failure = 0;
    }
}
const char *trace(void) { return events; }
'''


if __name__ == '__main__':
    unittest.main()
