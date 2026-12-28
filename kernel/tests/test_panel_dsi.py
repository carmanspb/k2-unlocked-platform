"""Exercise the production DSI profile and DRM mode selection callbacks."""
import ctypes
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

DRIVER = Path(__file__).resolve().parents[1] / 'drivers'


class PanelDsi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        directory = Path(cls.temp.name)
        source = (DRIVER / 'k2-panel.c').read_text()
        modes = re.findall(r'static const struct drm_display_mode k2_\w+_mode = \{.*?\n};',
                           source, re.S)
        functions = [re.search(r'static int ' + name + r'\(.*?\n}', source, re.S).group()
                     for name in ('k2_panel_get_modes', 'k2_dsi_probe')]
        harness = directory / 'harness.c'
        harness.write_text(PREFIX + '\n'.join(modes + functions) + SUFFIX)
        library = directory / 'harness.so'
        subprocess.run(['cc', '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror',
                        '-I', str(DRIVER), str(harness), '-o', str(library)],
                       check=True)
        cls.library = ctypes.CDLL(str(library))
        cls.library.profile.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)]

    def profile(self, nv3049):
        result = (ctypes.c_uint * 13)()
        self.assertEqual(self.library.profile(nv3049, result), 0)
        return list(result)

    def test_tjc_stock_video_profile(self):
        flags, lanes, fmt, bpc, *mode = self.profile(0)
        self.assertEqual(flags, (1 << 0) | (1 << 10) | (1 << 11))
        self.assertEqual((lanes, fmt, bpc), (2, 0, 6))
        self.assertEqual(mode, [25000, 480, 490, 500, 510, 800, 820, 824, 844])
        # Pinned Linux sun6i_dsi_setup_inst_loop: nonburst N1 = 49.
        # The previous burst flag yielded -28, wrapping the 12-bit N1.
        clock, active, _, _, total, *_ = mode
        burst_delay = ((total - active) * 150 // (clock // 1000 * 8)) - 50
        self.assertEqual(burst_delay, -28)
        self.assertEqual(burst_delay & 0xfff, 4068)
        delay = burst_delay & 0xfff if flags & (1 << 1) else 49
        self.assertEqual(delay, 49)

    def test_nv3049_profile_unchanged(self):
        flags, lanes, fmt, bpc, *mode = self.profile(1)
        self.assertEqual(flags, (1 << 0) | (1 << 1) | (1 << 10) | (1 << 11))
        self.assertEqual((lanes, fmt, bpc), (2, 0, 8))
        self.assertEqual(mode, [25000, 480, 490, 500, 510, 800, 820, 824, 844])


PREFIX = r'''
#include <stdbool.h>
#include <stddef.h>
#include <errno.h>
#include <string.h>
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
typedef unsigned int u32;
#define DRM_MODE_FLAG_NHSYNC 1
#define DRM_MODE_FLAG_NVSYNC 2
#define DRM_MODE_TYPE_DRIVER 1
#define DRM_MODE_TYPE_PREFERRED 2
#define DRM_BUS_FLAG_DE_HIGH 1
#define DRM_BUS_FLAG_PIXDATA_DRIVE_NEGEDGE 2
#define MEDIA_BUS_FMT_RGB666_1X18 0x1009
/* Values from pinned drm_mipi_dsi.h. */
#define MIPI_DSI_MODE_VIDEO (1u << 0)
#define MIPI_DSI_MODE_VIDEO_BURST (1u << 1)
#define MIPI_DSI_CLOCK_NON_CONTINUOUS (1u << 10)
#define MIPI_DSI_MODE_LPM (1u << 11)
#define MIPI_DSI_FMT_RGB888 0
#include "panel-data.h"
#include "k2-st7701.h"
struct k2_panel {
    bool dsi, nv3049, stock_rgb;
    const struct k2_spi_profile *spi;
};
struct drm_panel { struct k2_panel *ctx; };
struct drm_display_mode {
    unsigned int clock, hdisplay, hsync_start, hsync_end, htotal;
    unsigned int vdisplay, vsync_start, vsync_end, vtotal, flags, type;
};
struct drm_connector {
    int dev;
    struct { unsigned int bpc, width_mm, height_mm, bus_flags; } display_info;
};
struct mipi_dsi_device { int dev; unsigned int lanes, format, mode_flags; };
static struct drm_display_mode saved_mode;
static bool boot_nv3049;
static struct k2_panel *to_k2_panel(struct drm_panel *panel) { return panel->ctx; }
static struct drm_display_mode *drm_mode_duplicate(int dev, const struct drm_display_mode *mode) {
    (void)dev; saved_mode = *mode; return &saved_mode;
}
static void drm_mode_set_name(struct drm_display_mode *mode) { (void)mode; }
static void drm_mode_probed_add(struct drm_connector *c, struct drm_display_mode *m) {
    (void)c; (void)m;
}
#define drm_display_info_set_bus_formats(info, formats, count) \
    do { (void)(info); (void)(formats); (void)(count); } while (0)
static int k2_panel_probe(int *dev, struct mipi_dsi_device *dsi) {
    (void)dev; (void)dsi; return 0;
}
static int mipi_dsi_attach(struct mipi_dsi_device *dsi) { (void)dsi; return 0; }
static void k2_panel_remove(int *dev) { (void)dev; }
'''

SUFFIX = r'''
int profile(int nv3049, unsigned int *out) {
    struct mipi_dsi_device dsi = {0};
    struct k2_panel ctx = {.dsi = true, .nv3049 = nv3049};
    struct drm_panel panel = {&ctx};
    struct drm_connector connector = {0};
    boot_nv3049 = nv3049;
    (void)k2_find_spi_panel("st7701_9bit_spi_tjc_480_800");
    if (k2_dsi_probe(&dsi) || k2_panel_get_modes(&panel, &connector) != 1)
        return -1;
    out[0] = dsi.mode_flags; out[1] = dsi.lanes; out[2] = dsi.format;
    out[3] = connector.display_info.bpc; out[4] = saved_mode.clock;
    out[5] = saved_mode.hdisplay; out[6] = saved_mode.hsync_start;
    out[7] = saved_mode.hsync_end; out[8] = saved_mode.htotal;
    out[9] = saved_mode.vdisplay; out[10] = saved_mode.vsync_start;
    out[11] = saved_mode.vsync_end; out[12] = saved_mode.vtotal;
    return 0;
}
'''
