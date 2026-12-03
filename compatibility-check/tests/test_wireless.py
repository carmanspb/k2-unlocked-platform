# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Private bundle integrity, identity preservation and exact device-tree changes."""
import importlib.util
import json
import os
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('wireless', ROOT / 'compatibility-check/developer/wireless-diagnostic.py')
wireless = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wireless)
spec = importlib.util.spec_from_file_location('prepare', ROOT / 'compatibility-check/support/prepare-diagnostic.py')
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)

MAC = '02:00:00:00:00:01'
FIRMWARE = b'synthetic BCM4345 firmware FWID test-only' + bytes(32)
NVRAM = (b'# synthetic calibration\nboardrev=0x1\nboardtype=0x1\nccode=X2\n'
         b'regrev=0\nmacaddr=00:90:4c:c5:12:38\npa2ga0=1,2,3\n')
IDENTITY = {'model': 'k2-plus', 'source': 'observed-stock-wlan0', 'mac': MAC}


class WirelessBundle(unittest.TestCase):
    def bundle(self, root):
        inputs = root / 'inputs'
        inputs.mkdir()
        for name, data in [('firmware', FIRMWARE), ('nvram', NVRAM), ('identity', json.dumps(IDENTITY).encode())]:
            (inputs / name).write_bytes(data)
            (inputs / name).chmod(0o600)
        output = root / 'bundle'
        wireless.create(SimpleNamespace(firmware=inputs / 'firmware', nvram=inputs / 'nvram',
                                        identity=inputs / 'identity', output=output))
        return output

    def test_private_bundle_roundtrip_and_calibration_bytes_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = self.bundle(Path(temporary))
            result = wireless.load(folder)
            self.assertEqual(result['nvram'], NVRAM)
            self.assertEqual(result['firmware'], FIRMWARE)
            self.assertEqual(result['mac'], MAC)
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
            for path in folder.iterdir():
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(ValueError):
                wireless.load(folder, 'k2-pro')

    def test_tamper_extra_file_symlink_and_public_permissions_are_refused(self):
        for failure in ('tamper', 'extra', 'symlink', 'public'):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                folder = self.bundle(root)
                if failure == 'tamper':
                    (folder / wireless.NVRAM).write_bytes(NVRAM + b'pa5ga0=7\n')
                elif failure == 'extra':
                    (folder / 'account.json').write_text('{}')
                elif failure == 'symlink':
                    (folder / wireless.NVRAM).unlink()
                    (folder / wireless.NVRAM).symlink_to(root / 'inputs/nvram')
                else:
                    folder.chmod(0o755)
                with self.assertRaises((ValueError, OSError)):
                    wireless.load(folder)

    def test_public_identity_input_is_refused_before_creating_a_bundle(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            original = self.bundle(root)
            (root / 'inputs/identity').chmod(0o644)
            output = root / 'rejected-bundle'
            with self.assertRaises(ValueError):
                wireless.create(SimpleNamespace(firmware=original / wireless.FIRMWARE,
                                                nvram=original / wireless.NVRAM,
                                                identity=root / 'inputs/identity', output=output))
            self.assertFalse(output.exists())

    def test_invalid_or_unrelated_identity_and_calibration_are_refused(self):
        for identity in [dict(IDENTITY, model='k2-pro'), dict(IDENTITY, source='generated'),
                         dict(IDENTITY, account='fixture'), dict(IDENTITY, mac='01:00:00:00:00:01'),
                         dict(IDENTITY, mac='00:00:00:00:00:00'), dict(IDENTITY, mac='invalid')]:
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                wireless.validate(FIRMWARE, NVRAM, identity)
        for data in [NVRAM + b'boardrev=2\n', NVRAM + b'psk=fixture\n', NVRAM + b'\0',
                     NVRAM.replace(b'boardtype=0x1\n', b''),
                     NVRAM.replace(b'00:90:4c:c5:12:38', b'02:00:00:00:00:02'), b'x' * 65537]:
            with self.subTest(data_length=len(data)), self.assertRaises(ValueError):
                wireless.validate(FIRMWARE, data, IDENTITY)
        with self.assertRaises(ValueError):
            wireless.validate(b'wrong blob', NVRAM, IDENTITY)

    def test_ramdisk_adds_only_fixed_firmware_and_private_expectation(self):
        from test_diagnostic import ArchiveFormat
        bundle = {'firmware': FIRMWARE, 'nvram': NVRAM, 'mac': MAC}
        base = ArchiveFormat().unpack(prepare.ramdisk(b'busybox', b'logger')[0])
        new = ArchiveFormat().unpack(prepare.ramdisk(b'busybox', b'logger', wireless=bundle)[0])
        self.assertEqual({k: v for k, v in new.items() if k in base}, base)
        expected = {'lib', 'lib/firmware', 'lib/firmware/brcm',
                    'lib/firmware/brcm/' + wireless.FIRMWARE,
                    'lib/firmware/brcm/' + wireless.NVRAM, 'wireless.expected-mac'}
        self.assertEqual(new.keys() - base.keys(), expected)
        self.assertEqual(new['lib/firmware/brcm/' + wireless.NVRAM][1], NVRAM)
        self.assertEqual(new['wireless.expected-mac'][1], (MAC + '\n').encode())
        for name in expected:
            self.assertEqual(new[name][0][1] & 0o777, 0o700 if name in ('lib', 'lib/firmware', 'lib/firmware/brcm') else 0o600)

    def test_private_kernel_cache_is_protected_before_identity_is_copied(self):
        spec = importlib.util.spec_from_file_location('kernel', ROOT / 'kernel/build/build-kernel.py')
        kernel = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(kernel)
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            folder.chmod(0o755)
            old_mask = os.umask(0o022)
            try:
                plain = prepare.ramdisk(b'busybox', b'logger')[0]
                self.assertFalse(kernel.protect_private_initramfs(folder, plain))
                self.assertEqual(folder.stat().st_mode & 0o777, 0o755)
                private = prepare.ramdisk(b'busybox', b'logger', wireless={
                    'firmware': FIRMWARE, 'nvram': NVRAM, 'mac': MAC})[0]
                self.assertTrue(kernel.protect_private_initramfs(folder, private))
                self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
                check = folder / 'new-artifact'
                check.write_bytes(b'fixture')
                self.assertEqual(check.stat().st_mode & 0o777, 0o600)
            finally:
                os.umask(old_mask)


def tree(mac=None, compatible=b'brcm,bcm43456-fmac\0brcm,bcm4329-fmac\0', reg=1, mac_name='local-mac-address'):
    strings = b'compatible\0reg\0local-mac-address\0mac-address\0'
    def begin(name):
        data = name.encode() + b'\0'
        return struct.pack('>I', 1) + data + bytes(-len(data) % 4)
    def prop(name, value):
        return struct.pack('>III', 3, len(value), strings.index(name.encode() + b'\0')) + value + bytes(-len(value) % 4)
    structure = b''.join(begin(n) for n in ['', 'soc', 'mmc@4021000', 'wifi@1'])
    structure += prop('compatible', compatible) + prop('reg', struct.pack('>I', reg))
    if mac is not None:
        structure += prop(mac_name, mac)
    structure += struct.pack('>5I', 2, 2, 2, 2, 9)
    reservation = struct.pack('>4Q', 0x42000000, 0x100000, 0, 0)
    start = 40 + len(reservation)
    header = struct.pack('>10I', 0xd00dfeed, start + len(structure) + len(strings), start,
                         start + len(structure), 40, 17, 16, 0, len(strings), len(structure))
    return header + reservation + structure + strings


class WirelessTree(unittest.TestCase):
    def test_only_existing_wifi_node_mac_is_added_and_reservations_are_preserved(self):
        original = tree()
        updated = wireless.preserve_mac(original, MAC)
        _, before, _ = wireless.tree_properties(original)
        _, after, _ = wireless.tree_properties(updated)
        self.assertEqual(after, before | {(wireless.NODE, 'local-mac-address'): bytes.fromhex(MAC.replace(':', ''))})
        self.assertEqual(original[40:72], updated[40:72])
        self.assertEqual(wireless.preserve_mac(updated, MAC), updated)

    def test_wrong_function_or_conflicting_identity_is_refused(self):
        for data in [tree(reg=2), tree(compatible=b'brcm,other-fmac\0'),
                     tree(compatible=b'brcm,bcm43456-fmac\0'),
                     tree(mac=bytes.fromhex('020000000002')),
                     tree(mac=bytes.fromhex('020000000002'), mac_name='mac-address')]:
            with self.assertRaises(ValueError):
                wireless.preserve_mac(data, MAC)

    def test_malformed_bounds_reservation_map_and_tree_are_refused(self):
        variants = [b'truncated']
        for offset, value in [(4, 1), (8, 0), (12, 1), (20, 16), (32, 0xffffffff), (36, 0xffffffff)]:
            data = bytearray(tree())
            struct.pack_into('>I', data, offset, value)
            variants.append(bytes(data))
        data = bytearray(tree())
        data[56:72] = bytes([1]) * 16
        variants.append(bytes(data))
        for data in variants:
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                wireless.preserve_mac(data, MAC)
