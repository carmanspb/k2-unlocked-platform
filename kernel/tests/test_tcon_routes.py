"""Exercise the patched TCON initialization and source-version guards."""
import ctypes
import importlib.util
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class TconRoutes(unittest.TestCase):
    def test_initial_routes_and_idempotent_patch(self):
        spec = importlib.util.spec_from_file_location('support', ROOT / 'kernel/build/apply-kernel-support.py')
        support = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(support)
        original = '''\t\t\t\t    bit, 0, lock);
};

static int sun8i_tcon_top_bind(struct device *dev, struct device *master,
\t\t\t       void *data)
{
\t/*
\t * At least on H6, some registers have some bits set by default
\t * which may cause issues. Clear them here.
\t */
\twritel(0, regs + TCON_TOP_PORT_SEL_REG);
\twritel(0, regs + TCON_TOP_GATE_SRC_REG);

\t/*
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'drivers/gpu/drm/sun4i/sun8i_tcon_top.c'
            target.parent.mkdir(parents=True)
            target.write_text(original)
            support.apply_tcon_route_patch(root)
            patched = target.read_text()
            support.apply_tcon_route_patch(root)
            self.assertEqual(target.read_text(), patched)
            self.check_compiled_helper(root, patched)
            self.assertIn('writel(sun8i_tcon_top_initial_route(dev),', patched)
            target.write_text(original.replace('writel(0, regs + TCON_TOP_PORT_SEL_REG)',
                                               'writel(3, regs + TCON_TOP_PORT_SEL_REG)'))
            with self.assertRaisesRegex(ValueError, 'Unexpected TCON TOP source'):
                support.apply_tcon_route_patch(root)

    def check_compiled_helper(self, root, source):
        helper = re.search(r'static u32 sun8i_tcon_top_initial_route\(.*?\n}', source, re.S).group()
        harness = '''#include <string.h>
typedef unsigned int u32;
struct device_node { const char *compatible; };
struct device { struct device_node *of_node; };
#define TCON_TOP_PORT_DE1_MSK 0x30
#define FIELD_PREP(mask, value) (((value) << 4) & (mask))
static int of_device_is_compatible(struct device_node *n, const char *s) {
 return strcmp(n->compatible, s) == 0;
}
'''+helper+'''
u32 route(const char *name) {
 struct device_node node = { name };
 struct device dev = { &node };
 return sun8i_tcon_top_initial_route(&dev);
}
'''
        path = root / 'harness.c'
        path.write_text(harness)
        library = root / 'harness.so'
        subprocess.run(['cc', '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror',
                        str(path), '-o', str(library)], check=True, capture_output=True)
        route = ctypes.CDLL(str(library)).route
        route.argtypes = [ctypes.c_char_p]
        route.restype = ctypes.c_uint32
        self.assertEqual(route(b'allwinner,sun20i-d1-tcon-top'), 0x20)
        self.assertEqual(route(b'allwinner,sun20i-d1-tcon-top') & 3, 0)
        for name in (b'allwinner,sun8i-r40-tcon-top', b'allwinner,sun50i-h6-tcon-top'):
            self.assertEqual(route(name), 0)
