"""Exercise actual panel preparation callbacks with GPIO and timing traces."""
import ctypes
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
DRIVER = ROOT / 'kernel/drivers'


class PanelReset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        directory = Path(cls.temp.name)
        source = (DRIVER / 'k2-panel.c').read_text()
        functions = [re.search(r'static (?:void|int) ' + name + r'\(.*?\n}', source, re.S).group()
                     for name in ('k2_rgb_lines_prepare', 'k2_spi_prepare', 'k2_nv3049_reset', 'k2_tjc_reset',
                                  'k2_panel_reset_and_select', 'k2_panel_prepare', 'k2_panel_enable')]
        harness = directory / 'harness.c'
        harness.write_text(PREFIX + '\n'.join(functions) + SUFFIX)
        library = directory / 'harness.so'
        subprocess.run(['cc', '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror',
                        '-I', str(DRIVER), str(harness), '-o', str(library)],
                       check=True, capture_output=True)
        cls.library = ctypes.CDLL(str(library))
        cls.library.prepare.argtypes = [ctypes.c_int, ctypes.c_int]
        cls.library.trace.restype = ctypes.c_char_p

    def run_prepare(self, profile, fail=0):
        result = self.library.prepare(profile, fail)
        return result, self.library.trace().decode()

    def test_tjc_dual_reset_order(self):
        result, trace = self.run_prepare(1)
        self.assertEqual(result, 0)
        self.assertTrue(trace.startswith(
            'dir1=1;50ms;set1=0;50ms;set1=1;20ms;dir2=1;30ms;'
            'set2=0;30ms;set2=1;150ms;10ms;cmd01;'), trace)

        self.assertEqual(trace.count('254ms;'), 4)
        self.assertEqual(trace.count('cmd29;'), 1)
        self.assertTrue(trace.endswith(
            'cmd3a;cmd29;254ms;60ms;enabled=st7701_9bit_mipi_tjc_480_800;'), trace)

    def test_nv3049_keeps_its_pulse_timing_and_commands(self):
        result, trace = self.run_prepare(2)
        self.assertEqual(result, 0)
        self.assertTrue(trace.startswith(
            'dir1=0;set1=1;dir2=1;10ms;set2=0;10ms;set2=1;70ms;cmd01;'), trace)
        self.assertIn('cmdff;cmdff;cmdff;', trace)
        self.assertTrue(trace.endswith(
            'cmd3a;cmd11;220ms;cmd29;100ms;50ms;enabled=nv3049_mipi_tjc39_480_800;'), trace)

    def test_plus_does_not_request_the_dsi_secondary_reset(self):
        for profile in (0, 3):
            with self.subTest(profile=profile):
                result, trace = self.run_prepare(profile)
                self.assertEqual(result, 0)
                self.assertTrue(trace.startswith('dir1=1;'))
                self.assertNotIn('dir2=', trace)
                self.assertNotIn('set2=', trace)

    def test_gc9503_sleep_out_uses_minimum_elapsed_delay(self):
        for profile in (0, 4):  # stock diagnostic and normal GC9503
            with self.subTest(profile=profile):
                result, trace = self.run_prepare(profile)
                self.assertEqual(result, 0)
                self.assertIn('cmd11;120000us-121000us;cmd29;', trace)
        for profile in (1, 2, 3):  # unrelated DSI and ST7701 SPI
            with self.subTest(profile=profile):
                result, trace = self.run_prepare(profile)
                self.assertEqual(result, 0)
                self.assertNotIn('120000us-121000us;', trace)

    def test_failed_secondary_reset_does_not_send_commands(self):
        for profile in (1, 2):
            with self.subTest(profile=profile):
                result, trace = self.run_prepare(profile, 2)
                self.assertEqual(result, -5)
                self.assertNotIn('cmd', trace)
                self.assertTrue(trace.endswith('dir2=0;set1=0;off;'))


PREFIX = r'''
#include <stdbool.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdarg.h>
#include <string.h>
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define NV3049_ID "nv3049_mipi_tjc39_480_800"
#include "panel-data.h"
#include "k2-st7701.h"
#include "k2-nv3049.h"

struct gpio_desc { int id; };
struct k2_panel {
    bool dsi, nv3049, powered, stock_rgb;
    void *dev;
    int supplies[2], supply_count;
    struct gpio_desc *reset, *secondary_reset, *cs, *scl, *sda, *aux;
    const struct k2_spi_profile *spi;
};
struct drm_panel { struct k2_panel *ctx; };
static struct k2_panel *to_k2_panel(struct drm_panel *p) { return p->ctx; }
static char events[4096];
static int offset, failure;
static void event(const char *format, ...) {
    va_list args;
    va_start(args, format);
    offset += vsnprintf(events + offset, sizeof(events) - offset, format, args);
    va_end(args);
}
static int gpiod_direction_output(struct gpio_desc *gpio, int value) {
    event("dir%d=%d;", gpio->id, value);
    return gpio->id == failure ? -5 : 0;
}
static void gpiod_set_value_cansleep(struct gpio_desc *gpio, int value) {
    event("set%d=%d;", gpio->id, value);
}
static void msleep(unsigned int ms) { event("%ums;", ms); }
static void usleep_range(unsigned int us, unsigned int max) {
    if (us >= 20000)
        event("%uus-%uus;", us, max);
    else
        msleep(us / 1000);
}
static int regulator_bulk_enable(int count, int *supplies) {
    (void)count; (void)supplies; return 0;
}
static int regulator_bulk_disable(int count, int *supplies) {
    (void)count; (void)supplies; event("off;"); return 0;
}
static int k2_panel_write(struct k2_panel *ctx, const unsigned char *bytes, size_t count) {
    (void)ctx; (void)count; event("cmd%02x;", bytes[0]); return 0;
}
static int k2_panel_command(struct k2_panel *ctx, unsigned char cmd) {
    return k2_panel_write(ctx, &cmd, 1);
}
#define dev_info(dev, fmt, arg) do { (void)(dev); (void)(fmt); event("enabled=%s;", arg); } while (0)
'''

SUFFIX = r'''
int prepare(int profile, int fail) {
    struct gpio_desc gpios[] = {{1}, {2}, {3}, {4}, {5}, {6}};
    struct k2_panel ctx = {
        .dsi = profile == 1 || profile == 2, .nv3049 = profile == 2,
        .reset = &gpios[0], .cs = &gpios[2], .scl = &gpios[3],
        .sda = &gpios[4], .aux = &gpios[5],
        .secondary_reset = (profile == 1 || profile == 2) ? &gpios[1] : NULL,
        .spi = profile == 3 ? k2_find_spi_panel("st7701_9bit_spi_tjc_480_800") : NULL,
        .stock_rgb = profile == 0,
    };
    struct drm_panel panel = { &ctx };
    offset = 0; events[0] = 0; failure = fail;
    int ret = k2_panel_prepare(&panel);
    return ret ? ret : k2_panel_enable(&panel);
}
const char *trace(void) { return events; }
'''
