# SPDX-License-Identifier: GPL-3.0-only
"""Focused D1 UART configuration and RX threshold tests; not a hardware test."""
from pathlib import Path
import ctypes
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
PATCH = ROOT / 'kernel/patches/6.18.66/0022-serial-8250-dw-allwinner-d1-uart.patch'


class D1Uart5(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        path = Path(cls.directory.name)
        patched = '\n'.join(line[1:] for line in PATCH.read_text().splitlines()
                            if line.startswith((' ', '+')) and not line.startswith('+++'))
        names = ('dw8250_sunxi_d1_setup', 'serial8250_rxtrig_table',
                 'fcr_get_rxtrig_bytes', 'bytes_to_fcr_rxtrig')
        # Restrict start of function to one declaration line (no earlier function).
        bodies = [re.search(r'^static [^\n]*\b' + name + r'\([^\n]*\n\{.*?^}',
                            patched, re.M | re.S).group() for name in names]
        harness = path / 'uart.c'
        harness.write_text(PREFIX + '\n'.join(bodies) + SUFFIX)
        library = path / 'uart.so'
        subprocess.run(['cc', '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror',
                        '-Wno-unused-parameter', str(harness), '-o', str(library)],
                       check=True, capture_output=True)
        cls.lib = ctypes.CDLL(str(library))
        cls.lib.setup.argtypes = [ctypes.c_uint]
        cls.lib.setup.restype = ctypes.c_int
        cls.lib.get.argtypes = [ctypes.c_int]
        cls.lib.get.restype = ctypes.c_int
        cls.lib.select.argtypes = [ctypes.c_int]
        cls.lib.select.restype = ctypes.c_int

    def test_actual_setup_reads_only_fcc_and_preserves_safe_batch(self):
        for depth in (64, 256):
            with self.subTest(depth=depth):
                self.assertEqual(self.lib.setup(depth << 8 | 0x5), 0)
                self.assertEqual(self.lib.depth(), depth)
                self.assertEqual(self.lib.batch(), 16)
                self.assertEqual(self.lib.read_count(), 1)
                self.assertEqual(self.lib.read_offset(), 0xf0)
                self.assertTrue(self.lib.correct_configuration())
                self.assertEqual([self.lib.get(i) for i in range(4)],
                                 [1, depth // 4, depth // 2, depth - 2])

    def test_invalid_hardware_depth_fails_before_setting_port(self):
        for depth in (0, 1, 16, 63, 65, 255, 257, 1024):
            with self.subTest(depth=depth):
                self.assertEqual(self.lib.setup(depth << 8), -22)
                self.assertEqual(self.lib.depth(), 0)
                self.assertEqual(self.lib.batch(), 0)

    def test_d1_trigger_rounding_and_generic_fallback(self):
        self.assertEqual(self.lib.setup(256 << 8), 0)
        for value, selection in ((1, 0), (63, 0), (64, 1), (127, 1),
                                 (128, 2), (253, 2), (254, 3), (255, 3)):
            self.assertEqual(self.lib.select(value), selection * 64)
        self.lib.generic()
        self.assertEqual([self.lib.get(i) for i in range(4)], [1, 4, 8, 14])
        self.assertEqual(self.lib.select(8), 128)

    def test_board_selection_keeps_other_uart_nodes_generic(self):
        for model in ('k2-plus', 'k2-pro'):
            text = (ROOT / 'kernel/dts' / f'{model}.dts').read_text()
            nodes = dict(re.findall(r'\bserial@(250[0-9a-f]+)\s*\{(.*?)\n\t\t\};', text, re.S))
            self.assertEqual(set(nodes), {'2500000', '2500400', '2500800', '2500c00', '2501000', '2501400'})
            uart5 = nodes.pop('2501400')
            self.assertIn('compatible = "allwinner,sun20i-d1-uart", "snps,dw-apb-uart";', uart5)
            self.assertNotIn('dmas =', uart5)
            self.assertNotIn('dma-names =', uart5)
            self.assertIn('clocks = <&n4 0x43>;', uart5)
            self.assertIn('reg = <0x2501400 0x400>;', uart5)
            for address, node in nodes.items():
                with self.subTest(model=model, address=address):
                    self.assertIn('compatible = "snps,dw-apb-uart";', node)
                    self.assertIn('dmas =', node)
            pin = re.search(r'uart5-pb-pins\s*\{(.*?)\};', text, re.S).group(1)
            self.assertIn('pins = "PB4", "PB5";', pin)
            self.assertIn('bias-pull-up;', pin)
            self.assertIn('drive-strength = <10>;', pin)
        self.assertIn('/include/ "k2-pro.dts"', (ROOT / 'kernel/dts/k2.dts').read_text())


PREFIX = r'''
#include <stdint.h>
#include <string.h>
#include <errno.h>
typedef uint32_t u32;
#define SUNXI_UART_FCC 0xf0
#define SUNXI_UART_FCC_FIFO_DEPTH 0xffffff00u
#define FIELD_GET(mask, value) (((value) & (mask)) >> 8)
#define PORT_16550A 1
#define UPF_FIXED_TYPE 1
#define UART_CAP_FIFO 1
#define UART_CAP_NOTEMT 2
#define UART_CAP_AFE 4
#define UART_FCR_R_TRIG_MAX_STATE 4
#define UART_FCR_R_TRIG_SHIFT 6
#define UART_FCR_R_TRIG_BITS(x) (((x) >> 6) & 3)
#define UART_FCR_R_TRIG_00 0
#define UART_FCR_R_TRIG_11 192
#define dev_err_probe(dev, err, ...) (err)
struct uart_port {
    unsigned int type, flags, fifosize;
    int rs485_supported;
    void (*rs485_config)(void);
    void *dev;
};
struct uart_8250_port {
    struct uart_port port;
    unsigned int capabilities, tx_loadsz;
    unsigned char rxtrig_bytes[4], fcr;
    void (*rs485_start_tx)(void), (*rs485_stop_tx)(void);
};
static const struct { unsigned char rxtrig_bytes[4]; } uart_config[] = {{ {0} }, {{1,4,8,14}}};
#define up_to_u8250p(p) ((struct uart_8250_port *)(p))
static struct uart_8250_port mock;
static u32 register_value, register_address, reads;
static u32 dw8250_readl_ext(struct uart_port *p, int offset) {
    register_address = offset; reads++; return register_value;
}
static void serial8250_em485_config(void) {}
static void serial8250_em485_start_tx(void) {}
static void serial8250_em485_stop_tx(void) {}
static const int serial8250_em485_supported = 1;
'''
SUFFIX = r'''
int setup(unsigned int value) {
    memset(&mock, 0, sizeof(mock)); reads = 0; register_address = 0;
    register_value = value; return dw8250_sunxi_d1_setup(&mock.port);
}
int depth(void) { return mock.port.fifosize; }
int batch(void) { return mock.tx_loadsz; }
int read_count(void) { return reads; }
int read_offset(void) { return register_address; }
int correct_configuration(void) {
    return mock.port.type == PORT_16550A && mock.port.flags == UPF_FIXED_TYPE &&
           mock.capabilities == (UART_CAP_FIFO | UART_CAP_NOTEMT | UART_CAP_AFE) &&
           mock.port.rs485_supported == 1 && mock.port.rs485_config == serial8250_em485_config &&
           mock.rs485_start_tx == serial8250_em485_start_tx &&
           mock.rs485_stop_tx == serial8250_em485_stop_tx;
}
int get(int encoding) { mock.fcr = encoding << 6; return fcr_get_rxtrig_bytes(&mock); }
int select(int bytes) { return bytes_to_fcr_rxtrig(&mock, bytes); }
void generic(void) { memset(&mock, 0, sizeof(mock)); mock.port.type = PORT_16550A; }
'''
