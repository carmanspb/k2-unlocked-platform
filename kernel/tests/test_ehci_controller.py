"""Exercise per-controller EHCI selection using the actual patched C helper."""
import ctypes
import importlib.util
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
PATCH = ROOT / 'kernel/patches/6.18.66/0016-usb-ehci-controller-interrupt-threshold.patch'


def original_context():
    lines = []
    collecting = False
    for row in PATCH.read_text().splitlines(keepends=True):
        if row.startswith('@@ '):
            start = int(re.match(r'@@ -(\d+)', row).group(1))
            lines.extend('\n' for _ in range(start - 1 - len(lines)))
            collecting = True
        elif collecting and row[:1] in (' ', '-'):
            lines.append(row[1:])
    return ''.join(lines)


class ControllerThreshold(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.root = Path(cls.directory.name)
        spec = importlib.util.spec_from_file_location('support', ROOT / 'kernel/build/apply-kernel-support.py')
        cls.support = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.support)
        target = cls.root / 'drivers/usb/host/ehci-hcd.c'
        target.parent.mkdir(parents=True)
        target.write_text(original_context())
        cls.support.apply_ehci_controller_threshold_patch(cls.root)
        patched = target.read_text()
        cls.support.apply_ehci_controller_threshold_patch(cls.root)
        if patched != target.read_text():
            raise AssertionError('Controller patch is not repeatable')
        body = re.search(r'static u32 ehci_irq_threshold\([^\n]+\n\{.*?^\}', patched, re.S | re.M).group()
        harness = cls.root / 'threshold.c'
        harness.write_text('''#include <stdint.h>
typedef uint32_t u32;
struct device { int present; u32 value; };
struct usb_hcd { struct { struct device *controller; } self; };
struct ehci_hcd { struct usb_hcd *hcd; };
static int log2_irq_thresh;
#define ehci_to_hcd(ehci) ((ehci)->hcd)
#define ehci_info(...) ((void)0)
#define ehci_warn(...) ((void)0)
static int device_property_read_u32(struct device *dev, const char *key, u32 *out) {
    (void)key;
    if (!dev->present) return -1;
    *out = dev->value;
    return 0;
}
''' + body + '''
u32 select_threshold(int fallback, int present, u32 value) {
    struct device dev = {present, value};
    struct usb_hcd hcd = {{&dev}};
    struct ehci_hcd ehci = {&hcd};
    log2_irq_thresh = fallback;
    return ehci_irq_threshold(&ehci);
}
int default_after_selection(void) { return log2_irq_thresh; }
''')
        library = cls.root / 'threshold.so'
        subprocess.run(['cc', '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror', str(harness), '-o', str(library)], check=True)
        cls.library = ctypes.CDLL(str(library))
        cls.library.select_threshold.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint32]
        cls.library.select_threshold.restype = ctypes.c_uint32

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_controller_override_does_not_change_other_controllers(self):
        self.assertEqual(self.library.select_threshold(3, 1, 6), 64 << 16)
        self.assertEqual(self.library.default_after_selection(), 3)
        self.assertEqual(self.library.select_threshold(3, 1, 0), 1 << 16)
        self.assertEqual(self.library.default_after_selection(), 3)
        self.assertEqual(self.library.select_threshold(3, 0, 0), 8 << 16)

    def test_every_supported_interval_reaches_the_register_field(self):
        for value in range(7):
            with self.subTest(value=value):
                self.assertEqual(self.library.select_threshold(3, 1, value), 1 << (16 + value))

    def test_invalid_property_keeps_the_default(self):
        for value in (7, 32, 0xffffffff):
            with self.subTest(value=value):
                self.assertEqual(self.library.select_threshold(3, 1, value), 8 << 16)

    def test_invalid_module_default_is_safely_bounded(self):
        for value in (-1, 7, 0x7fffffff):
            with self.subTest(value=value):
                self.assertEqual(self.library.select_threshold(value, 0, 0), 1 << 16)
                self.assertEqual(self.library.select_threshold(value, 1, 6), 64 << 16)

    def test_camera_batching_requires_every_stream_identity_check(self):
        patch = PATCH.with_name('0017-uvc-chamber-packet-batching.patch').read_text()
        added = '\n'.join(line[1:] for line in patch.splitlines() if line.startswith('+'))
        body = re.search(r'static unsigned int k2_capture_limit.*?^}', added, re.S | re.M).group()
        source = self.root / 'camera.c'
        source.write_text('''#define K2_CHAMBER_PACKETS 64
#define UVC_MAX_PACKETS 32
#define USB_SPEED_HIGH 3
#define usb_endpoint_is_isoc_in(ep) ((ep)->isoc_in)
#define le16_to_cpu(x) (x)
#define device_property_read_bool(controller, key) (controller)
struct usb_endpoint_descriptor { int isoc_in, bInterval; };
struct usb_bus { void *root_hub; int controller; };
struct usb_device {
    void *parent;
    struct usb_bus *bus;
    int portnum, speed;
    struct { int idVendor, idProduct; } descriptor;
};
''' + body + '''
int main(void) {
    struct usb_bus bus = { &bus, 1 };
    struct usb_device dev = { &bus, &bus, 1, 3, { 0x1d6c, 0x0103 } };
    struct usb_endpoint_descriptor ep = { 1, 1 };
    if (k2_capture_limit(&dev, &ep) != 64) return 1;
#define CHECK(field, bad, good) do { field = bad; if (k2_capture_limit(&dev, &ep) != 32) return 2; field = good; } while (0)
    CHECK(dev.parent, &dev, &bus);
    CHECK(dev.portnum, 2, 1);
    CHECK(dev.speed, 2, 3);
    CHECK(ep.isoc_in, 0, 1);
    CHECK(ep.bInterval, 2, 1);
    CHECK(dev.descriptor.idVendor, 1, 0x1d6c);
    CHECK(dev.descriptor.idProduct, 2, 0x0103);
    CHECK(bus.controller, 0, 1);
    return 0;
}
''')
        binary = self.root / 'camera'
        subprocess.run(['cc', '-Wall', '-Werror', str(source), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)

    def test_only_matching_bulk_capture_batches_four_of_five_buffers(self):
        patch = PATCH.with_name('0018-uvc-chamber-bulk-irq.patch').read_text()
        body = '\n'.join(line[1:] for line in patch.split('--- a/drivers/usb/host/ehci.h')[0].splitlines()
                         if line.startswith('+\t'))
        source = self.root / 'bulk.c'
        self.write_bulk_fixture(source, body)
        binary = self.root / 'bulk'
        subprocess.run(['cc', '-Wall', '-Werror', str(source), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)

    def write_bulk_fixture(self, source, body):
        source.write_text('''#define V4L2_BUF_TYPE_VIDEO_CAPTURE 1
#define USB_SPEED_HIGH 3
#define UVC_URBS 5
#define URB_NO_INTERRUPT 8
#define usb_pipebulk(p) ((p) & 2)
#define usb_pipein(p) ((p) & 1)
#define le16_to_cpu(x) (x)
#define device_property_read_bool(c,k) (c)
#define dev_info(...) ((void)0)
#define for_each_uvc_urb(u,s) for ((u)=(s)->uvc_urb; (u)<(s)->uvc_urb+5; ++(u))
#define uvc_urb_index(u) ((u)-stream->uvc_urb)
struct bus { void *root_hub; int controller; };
struct usb { struct bus *bus; void *parent; int portnum, speed; struct { int idVendor, idProduct; } descriptor; };
struct dev { struct usb *udev; };
struct urb { int pipe, transfer_flags; };
struct buffer { struct urb *urb; };
struct capture { int type; struct dev *dev; struct buffer uvc_urb[5]; };
static int check(struct capture *stream, int batch) {
    struct buffer *uvc_urb;
    for_each_uvc_urb(uvc_urb, stream) uvc_urb->urb->transfer_flags = 4;
''' + body + '''
    for (int i=0; i<5; ++i)
        if (stream->uvc_urb[i].urb->transfer_flags != (batch && i<4 ? 12 : 4)) return 1;
    return 0;
}
int main(void) {
    struct bus bus = { &bus, 1 };
    struct usb usb = { &bus, &bus, 1, 3, { 0x1d6c, 0x0103 } };
    struct dev dev = { &usb };
    struct capture stream = { .type=1, .dev=&dev };
    struct urb requests[5];
    for (int i=0; i<5; ++i) { requests[i].pipe=3; stream.uvc_urb[i].urb=&requests[i]; }
    if (check(&stream, 1)) return 1;
#define MISS(field, bad, good) do { field=bad; if (check(&stream,0)) return 2; field=good; } while (0)
    MISS(usb.parent, &usb, &bus);
    MISS(bus.controller, 0, 1);
    MISS(usb.portnum, 2, 1);
    MISS(usb.speed, 2, 3);
    MISS(usb.descriptor.idVendor, 0x32e6, 0x1d6c);
    MISS(usb.descriptor.idProduct, 0x9221, 0x0103);
    MISS(requests[0].pipe, 1, 3);
    MISS(requests[0].pipe, 2, 3);
    MISS(stream.type, 0, 1);
    return 0;
}
''')

    def test_uvc_capture_modes_match_the_camera_profiles(self):
        patch = PATCH.with_name('0019-uvc-camera-modes.patch').read_text()
        added = '\n'.join(line[1:] for line in patch.splitlines() if line.startswith('+'))
        body = added[added.index('static bool k2_camera_15fps'):added.index('static DEVICE_ATTR_RO')]
        source = self.root / 'modes.c'
        source.write_text('''#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>
typedef unsigned int u32;
#define V4L2_PIX_FMT_MJPEG 1
#define V4L2_PIX_FMT_H264 2
#define dev_get_drvdata(dev) ((dev)->stream)
#define sysfs_emit(buf, ...) snprintf(buf, 100, __VA_ARGS__)
struct uvc_frame { unsigned wWidth, wHeight, bFrameIntervalType; const u32 *dwFrameInterval; };
struct uvc_format { unsigned fcc, nframes; struct uvc_frame *frames; };
struct uvc_streaming { unsigned nformats; struct uvc_format *formats; };
struct device { struct uvc_streaming *stream; };
struct device_attribute;
''' + body + '''
int main(void) {
    char buf[100];
    u32 discrete[]={333333,666667};
    u32 range[]={333333,1000000,333333};
    struct uvc_frame frames[]={{1920,1080,2,discrete},{1280,720,0,range},{1600,1200,1,discrete}};
    struct uvc_format formats[]={{2,2,frames},{1,1,&frames[2]}};
    struct uvc_streaming stream={2,formats};
    struct device dev={&stream};
    k2_camera_modes_show(&dev,NULL,buf);
    if (strcmp(buf,"h264-1080p15 h264-720p15 mjpg-1200p\\n")) return 1;
    discrete[1]=500000;
    range[2]=0;
    k2_camera_modes_show(&dev,NULL,buf);
    return strcmp(buf,"mjpg-1200p\\n") != 0;
}
''')
        binary = self.root / 'modes'
        subprocess.run(['cc', '-Wall', '-Werror', str(source), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)

    def test_plus_and_pro_describe_the_same_usb_controller_hardware(self):
        trees = [(ROOT / 'kernel/dts' / name).read_text() for name in ('k2-plus.dts', 'k2-pro.dts')]
        for address in ('4101000', '4200000'):
            nodes = [re.search(r'usb@' + address + r'\s*\{(.*?)\};', tree, re.S).group(1) for tree in trees]
            for key in ('compatible', 'reg', 'interrupts', 'clocks', 'resets', 'phys'):
                with self.subTest(address=address, key=key):
                    values = [re.search(r'\b' + key + r'\s*=\s*(.*?);', node).group(1) for node in nodes]
                    self.assertEqual(values[0], values[1])
        for tree in trees:
            camera = re.search(r'usb@4101000\s*\{(.*?)\};', tree, re.S).group(1)
            external = re.search(r'usb@4200000\s*\{(.*?)\};', tree, re.S).group(1)
            self.assertIn('k2,log2-irq-threshold = <0>;', camera)
            self.assertIn('k2,chamber-camera;', camera)
            self.assertNotIn('k2,chamber-camera;', external)
            self.assertIn('k2,log2-irq-threshold = <0>;', external)

    def test_recent_decoder_and_display_nodes_match_on_both_models(self):
        trees = [(ROOT / 'kernel/dts' / name).read_text() for name in ('k2-plus.dts', 'k2-pro.dts')]
        for node in ('video-codec@1c0e000', 'video-decoder-pool'):
            bodies = [re.search(re.escape(node) + r'\s*\{(.*?)\};', tree, re.S).group(1) for tree in trees]
            self.assertEqual(bodies[0], bodies[1], node)
        for tree in trees:
            self.assertIn('allwinner,sun20i-d1-tcon-top', tree)
