# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Test actual Ethernet fallback helper with synthetic SID cells."""
import ctypes
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
PATCH = ROOT / 'kernel/patches/6.18.66/0023-net-sun8i-stable-ethernet-mac.patch'


class SidEthernetMac(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        directory = Path(cls.directory.name)
        source = directory / 'test.c'
        # Compile the unmodified production helper, supplying only the hardware/crypto APIs.
        added = '\n'.join(line[1:] for line in PATCH.read_text().splitlines()
                          if line.startswith('+') and not line.startswith('+++'))
        start = added.index('static int sun8i_dwmac_sid_mac(')
        end = added.index('\n}', start) + 2
        helper = added[start:end]
        core_patch = PATCH.read_text().split('diff --git a/drivers/net/ethernet/stmicro/stmmac/stmmac_main.c', 1)[1]
        core_patch = core_patch.split('diff --git ', 1)[0]
        core = '\n'.join(line[1:] for line in core_patch.splitlines()
                         if line.startswith((' ', '+')) and not line.startswith('+++'))
        start = core.index('static void stmmac_check_ether_addr(')
        end = core.index('\n}', start) + 2
        checker = core[start:end]
        harness = (ROOT / 'kernel/tests/fixtures/ethernet_mac_harness.c').read_text()
        source.write_text(harness.replace('/* SID_HELPER */', helper)
                          .replace('/* ADDRESS_CHECKER */', checker))
        library = directory / 'test.so'
        subprocess.run(['cc', '-shared', '-fPIC', '-O2', '-Wall', '-Werror',
                        str(source), '-o', str(library)], check=True)
        cls.lib = ctypes.CDLL(str(library))
        cls.hash_type = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p)
        cls.lib.run.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                               ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, cls.hash_type]

    def run_sid(self, value, model=1, named=1, get_error=0, read_error=0):
        seen = []

        @self.hash_type
        def hash_sid(source, length, destination):
            seen.append(ctypes.string_at(source, length))
            ctypes.memmove(destination, hashlib.md5(seen[-1], usedforsecurity=False).digest(), 16)

        address = ctypes.create_string_buffer(6)
        result = self.lib.run(value, len(value), address, model, named, get_error, read_error, hash_sid)
        return result, address.raw, seen, self.lib.accesses()

    def test_stock_compatible_known_vectors_and_repeated_boots(self):
        for sid, expected in [(bytes(range(16)), '1aefe9afe029'),
                              (bytes.fromhex('00680000000000000000000000000000'), '4aa602f25d68')]:
            with self.subTest(sid=sid.hex()):
                outcome = self.run_sid(sid)
                self.assertEqual(outcome, (0, bytes.fromhex(expected), [sid], 111))
                self.assertEqual(self.run_sid(sid), outcome)
                self.assertEqual(outcome[1][0] & 3, 2)

    def test_invalid_or_unavailable_sid_never_fabricates_shared_mac(self):
        zero = bytes(6)
        for value in (b'', bytes(15), bytes(17), bytes(16), bytes([255]) * 16):
            self.assertEqual(self.run_sid(value), (-22, zero, [], 111))
        self.assertEqual(self.run_sid(bytes(range(16)), get_error=-517), (-517, zero, [], 100))
        self.assertEqual(self.run_sid(bytes(range(16)), read_error=-5), (-5, zero, [], 111))

    def test_opt_in_only_without_reading_other_hardware(self):
        for model, named in ((0, 1), (1, 0), (0, 0)):
            self.assertEqual(self.run_sid(bytes(range(16)), model=model, named=named),
                             (0, bytes(6), [], 0))

    def test_standard_and_hardware_addresses_precede_fallback(self):
        zero = bytes(6)
        firmware = bytes.fromhex('001122334455')
        hardware = bytes.fromhex('02446688aacc')
        fallback = self.run_sid(bytes(range(16)))[1]
        for first, second, third, expected, accesses in (
                (firmware, hardware, fallback, firmware, 0),
                (zero, hardware, fallback, hardware, 10),
                (zero, zero, fallback, fallback, 10),
                (zero, zero, zero, zero, 11),
                (zero, bytes.fromhex('010000000000'), fallback, fallback, 10)):
            address = ctypes.create_string_buffer(6)
            self.assertEqual(self.lib.choose(first, second, third, address), accesses)
            self.assertEqual(address.raw, expected)

    def test_all_model_trees_use_existing_16_byte_sid_without_pin_changes(self):
        for model in ('k2-plus', 'k2-pro', 'k2'):
            dts = (ROOT / 'kernel/dts' / f'{model}.dts').read_text()
            if model == 'k2':
                self.assertIn('/include/ "k2-pro.dts"', dts)
                dts = (ROOT / 'kernel/dts/k2-pro.dts').read_text()
            self.assertIn('nvmem-cell-names = "allwinner,sid-chipid";', dts)
            self.assertIn('nvmem-cells = <&n1c>;', dts)
            self.assertIn('n1c: chipid@0 {\n\t\t\t\treg = <0x0 0x10>;', dts)
