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
            self.assertIn('k2,log2-irq-threshold = <6>;', camera)
            self.assertIn('k2,log2-irq-threshold = <0>;', external)

    def test_recent_decoder_and_display_nodes_match_on_both_models(self):
        trees = [(ROOT / 'kernel/dts' / name).read_text() for name in ('k2-plus.dts', 'k2-pro.dts')]
        for node in ('video-codec@1c0e000', 'video-decoder-pool'):
            bodies = [re.search(re.escape(node) + r'\s*\{(.*?)\};', tree, re.S).group(1) for tree in trees]
            self.assertEqual(bodies[0], bodies[1], node)
        for tree in trees:
            self.assertIn('allwinner,sun20i-d1-tcon-top', tree)
