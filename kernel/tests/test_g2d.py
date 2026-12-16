"""Check conversion buffer bounds and the dedicated T113 register backend."""
import ctypes
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
DRIVER = ROOT / 'kernel/drivers/k2-g2d-main.c'


def function(source, name):
    return re.search(r'static [^\n]+\b' + name + r'\([^;]*?\n\{.*?^\}', source, re.S | re.M).group()


def format_harness(source):
    structure = re.search(r'struct g2d_fmt \{.*?^\};', source, re.S | re.M).group()
    functions = '\n'.join(function(source, name) for name in
                          ('g2d_plane_pitch', 'g2d_plane_size', 'g2d_fill_pix', 'g2d_alpha_mode', 'g2d_find_fmt'))
    formats = re.search(r'static const struct g2d_fmt g2d_formats\[\] = \{.*?^\};', source, re.S | re.M).group()
    macro = re.search(r'#define RGB_FMT.*?\n[^\n]+', source).group()
    return r'''
#include <sys/time.h>
#include <linux/videodev2.h>
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
typedef uint32_t u32;
typedef uint8_t u8;
#define ARRAY_SIZE(x) (sizeof(x)/sizeof((x)[0]))
#define G2D_MIN_SIZE 16
#define G2D_MAX_SIZE 2048
#define G2D_PITCH_ALIGN 16
#define G2D_BLD_ALPHA_LIMITED_YUV 2
#define BIT(x) (1U << (x))
#define round_up(x,y) (((x) + (y) - 1) & ~((__typeof__(x))(y) - 1))
#define round_down(x,y) ((x) & ~((__typeof__(x))(y) - 1))
#define max(x,y) ((u32)(x) > (u32)(y) ? (u32)(x) : (u32)(y))
#define min(x,y) ((u32)(x) < (u32)(y) ? (u32)(x) : (u32)(y))
#define clamp_val(x,lo,hi) min(max(x,lo),hi)
#define clamp(x,lo,hi) clamp_val(x,lo,hi)
''' + structure + '\n' + macro + '\n' + formats + '\n' + functions + r'''
unsigned supported(u32 fourcc,unsigned capture) { return g2d_find_fmt(fourcc,capture)!=NULL; }
u32 alpha(unsigned yuv, u32 quantization) {
    struct g2d_fmt fmt={.yuv=yuv};return g2d_alpha_mode(&fmt,quantization);
}
void bounds(u32 width, u32 height, u32 pitch, unsigned format, u32 *out) {
    struct v4l2_pix_format pix = {.width=width,.height=height,.bytesperline=pitch};
    struct g2d_fmt fmt = {.planes=1,.bytes={format}};
    if (!format) {
        fmt.planes=2;fmt.bytes[0]=1;fmt.bytes[1]=2;
        fmt.hshift[1]=1;fmt.vshift[1]=1;
    }
    g2d_fill_pix(&pix,&fmt);
    out[0]=pix.width;out[1]=pix.height;out[2]=pix.bytesperline;out[3]=pix.sizeimage;
}
'''


def hardware_stub():
    return r"""
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <stdlib.h>
typedef uint32_t u32;
typedef uint32_t __le32;
#define BIT(x) (1U << (x))
#define G2D_CL_DIRTY BIT(0)
#define le32_to_cpu(x) (x)
#define lower_32_bits(x) ((u32)(x))
#define wmb() ((void)0)
struct g2d_dev { void *regs; void *cl_cpu; uint64_t cl_dma; };
struct g2d_rcq_header { __le32 addr_low,len,flags,reg_offset; };
static u32 registers[0x40000/4], commands[4096/4], offsets[64];
static unsigned writes;
static void record(void *address, u32 value) {
    size_t offset=(unsigned char *)address-(unsigned char *)registers;
    if (offset>=sizeof(registers) || writes>=64 || offset%4) abort();
    offsets[writes++]=offset;registers[offset/4]=value;
}
#define writel(value,address) record(address,value)
u32 value(unsigned offset) { return registers[offset/4]; }
u32 write_offset(unsigned index) { return offsets[index]; }
unsigned write_count(void) { return writes; }
"""


def hardware_harness(source):
    header = (ROOT / 'kernel/drivers/k2-g2d.h').read_text()
    constants = '\n'.join(line for line in header.splitlines() if
                          line.startswith(('#define G2D_T113_', '#define G2D_MIXER_', '#define G2D_RCQ_')))
    functions = '\n'.join(function(source, name) for name in
                          ('g2d_write', 'g2d_hw_open', 'g2d_hw_recover', 'g2d_hw_start'))
    wrapper = r"""
void simulate(unsigned stage) {
    struct g2d_dev dev={registers,commands,0x40000000};
    memset(registers,0,sizeof(registers));memset(commands,0,sizeof(commands));writes=0;
    if (!stage) { g2d_hw_open(&dev);return; }
    if (stage==1) { g2d_hw_recover(&dev);return; }
    struct g2d_rcq_header *h=(void *)commands;
    h[0]=(struct g2d_rcq_header){0x40000100,4,1,0x3000};
    h[1]=(struct g2d_rcq_header){0x40000100,4,1,0x100};
    h[2]=(struct g2d_rcq_header){0x40000100,4,0,0x28000};
    commands[0x100/4]=0x12345678;g2d_hw_start(&dev,3*sizeof(*h));
}
"""
    return hardware_stub() + constants + '\n' + functions + wrapper


class G2D(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        root = Path(cls.directory.name)
        source = DRIVER.read_text()
        (root / 'bounds.c').write_text(format_harness(source))
        subprocess.run(['cc', '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror',
                        str(root / 'bounds.c'), '-o', str(root / 'bounds.so')], check=True)
        (root / 'hardware.c').write_text(hardware_harness(source))
        subprocess.run(['cc', '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror',
                        str(root / 'hardware.c'), '-o', str(root / 'hardware.so')], check=True)
        cls.hardware = ctypes.CDLL(str(root / 'hardware.so'))
        cls.library = ctypes.CDLL(str(root / 'bounds.so'))
        cls.library.bounds.argtypes = [ctypes.c_uint32] * 4 + [ctypes.POINTER(ctypes.c_uint32)]

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def bounds(self, width, height, pitch, fmt):
        values = (ctypes.c_uint32 * 4)()
        self.library.bounds(width, height, pitch, fmt, values)
        return list(values)

    def test_hd_camera_buffer_sizes(self):
        self.assertEqual(self.bounds(1920, 1080, 0, 0), [1920, 1080, 1920, 3110400])
        self.assertEqual(self.bounds(1920, 1080, 0, 3), [1920, 1080, 5760, 6220800])

    def test_untrusted_dimensions_and_stride_stay_bounded(self):
        for fmt in (0, 2, 3, 4):
            for value in (0, 1, 15, 17, 2049, 0xfffffff0, 0xffffffff):
                with self.subTest(format=fmt, value=value):
                    w, h, pitch, size = self.bounds(value, value, value, fmt)
                    self.assertTrue(16 <= w <= 2048 and w % 2 == 0)
                    self.assertTrue(16 <= h <= 2048 and h % 2 == 0)
                    self.assertTrue(w * max(1, fmt) <= pitch <= 2048 * max(1, fmt))
                    self.assertTrue(0 < size <= 2048 * 2048 * 4)

    def test_both_models_describe_the_same_dedicated_engine(self):
        nodes = []
        for model in ('k2-plus', 'k2-pro'):
            source = (ROOT / 'kernel/dts' / (model + '.dts')).read_text()
            nodes.append(re.search(r'g2d@5410000\s*\{(.*?)\};', source, re.S).group(1))
        self.assertEqual(nodes[0], nodes[1])
        for setting in ('<0x05410000 0x40000>', '<0x0 0x59 0x4>',
                        '<&n4 0x1f>, <&n4 0x20>, <&n4 0x35>', '<&n4 0x3>'):
            self.assertIn(setting, nodes[0])

    def test_clock_and_reset_uploads_stay_in_the_g2d_block(self):
        self.hardware.simulate(0)
        self.assertEqual([self.hardware.write_offset(i) for i in range(4)], [0, 4, 8, 0x104])
        self.hardware.simulate(1)
        self.assertEqual([self.hardware.write_offset(i) for i in range(5)], [0x28, 0x20, 0x24, 8, 8])

    def test_start_programs_t113_queue_then_rings_doorbell(self):
        self.hardware.simulate(2)
        self.assertEqual(self.hardware.write_count(), 8)
        self.assertEqual([self.hardware.write_offset(i) for i in range(8)],
                         [0x28, 0x20, 0x2c, 0x30, 0x34, 0x24, 0x20, 0x28])
        self.hardware.value.restype = ctypes.c_uint32
        self.assertEqual(self.hardware.value(0x2c), 0x40000000)
        self.assertEqual(self.hardware.value(0x34), 48)
        self.assertEqual(self.hardware.value(0x20), 1 << 4)
        self.assertEqual(self.hardware.value(0x28), 1)
        self.assertEqual(self.hardware.value(0x3000), 0)

    def test_conversion_matrices_preserve_neutral_grayscale(self):
        source = (ROOT / 'kernel/drivers/k2-g2d-tables.c').read_text()
        for standard in ('601', '709'):
            table = re.search(r'k2_g2d_csc_' + standard + r'\[2\]\[G2D_CSC_WORDS\] = \{(.*?)\n\};',
                              source, re.S).group(1)
            values = [int(value, 16) for value in re.findall(r'0x[0-9a-f]+', table)]
            signed = [value - (1 << 32) if value >= 1 << 31 else value for value in values]
            for full in (0, 1):
                levels = (0, 64, 128, 192, 255) if full else (16, 71, 126, 181, 235)
                for y, expected in zip(levels, (0, 64, 128, 192, 255)):
                    for channel in range(3):
                        row = signed[full * 12 + channel * 4:full * 12 + channel * 4 + 4]
                        result = max(0, min(255, (row[0] * y + row[1] * 128 + row[2] * 128 + row[3]) >> 10))
                        self.assertLessEqual(abs(result - expected), 2, (standard, full, y, channel))

    def test_full_range_uses_zero_based_blender_arithmetic(self):
        self.assertEqual(self.library.alpha(1, 1), 0)
        self.assertEqual(self.library.alpha(1, 2), 2)
        self.assertEqual(self.library.alpha(1, 0), 2)
        for quantization in (0, 1, 2):
            self.assertEqual(self.library.alpha(0, quantization), 0)

    def test_only_requested_formats_are_exposed(self):
        rgb = int.from_bytes(b'RGB3', 'little')
        nv12 = int.from_bytes(b'NV12', 'little')
        self.assertTrue(self.library.supported(rgb, 0))
        self.assertTrue(self.library.supported(rgb, 1))
        self.assertTrue(self.library.supported(nv12, 0))
        self.assertFalse(self.library.supported(nv12, 1))
        self.assertFalse(self.library.supported(int.from_bytes(b'NV21', 'little'), 0))

    def test_completion_retires_timeout_before_starting_next_job(self):
        source = DRIVER.read_text()
        irq = function(source, 'g2d_irq')
        self.assertLess(irq.index('cancel_delayed_work_sync'), irq.index('g2d_job_done'))
        resources = function(source, 'g2d_resources')
        self.assertIn('devm_request_threaded_irq(dev, irq, NULL, g2d_irq', resources)
        self.assertIn('IRQF_ONESHOT', resources)

    def test_fixed_engine_cannot_be_unbound_with_live_handles(self):
        source = DRIVER.read_text()
        driver = re.search(r'static struct platform_driver g2d_driver = \{.*?^\};',
                           source, re.S | re.M).group()
        self.assertIn('.suppress_bind_attrs = true', driver)
        self.assertIn('.owner = THIS_MODULE', source)
