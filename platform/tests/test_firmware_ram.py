"""Exercise update ordering without opening a block device or changing boot selection."""
from contextlib import nullcontext
import hashlib
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "platform/update"), str(ROOT / "shared")]
import firmware_ram as ram
import firmware_handoff as handoff


class FirmwareRAM(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.stage = Path(work.name)
        self.target = dict(assembly='a' * 64, kernel='6.18', files={'boot.img': 'b' * 64, 'rootfs.ext4': 'c' * 64})
        display = patch.object(ram, 'show')
        display.start()
        self.addCleanup(display.stop)

    def test_slot_origin(self):
        for slot, minor in [('A', 6), ('B', 7)]:
            args = f'root=/dev/mmcblk0p{minor} k2_maintenance=1 k2_archive=hash'
            self.assertEqual(ram.source_slot(args, 'hash'), slot)
            for bad in [args + ' root=/dev/mmcblk0p6', args.replace('hash', 'wrong'),
                        args.replace('maintenance=1', 'maintenance=0')]:
                with self.assertRaises(ValueError):
                    ram.source_slot(bad, 'hash')

    def test_secure_memory(self):
        tree = bytearray(40)
        struct.pack_into('>I', tree, 16, 40)
        for start, size in [(0, 0), (0x41900001, 0x700000), (0x41900000, 0x6fffff)]:
            with self.assertRaises(ValueError):
                handoff.verify_reservations(tree + struct.pack('>QQ', start, size) + bytes(16))
        handoff.verify_reservations(tree + struct.pack('>QQ', 0x41900000, 0x700000) + bytes(16))

    def slot_roots(self):
        stock, k2 = self.stage / 'stock', self.stage / 'k2'
        (stock / 'usr/bin').mkdir(parents=True)
        for name in ('keybox', 'get_sn_mac.sh'):
            (stock / 'usr/bin' / name).touch()
        k2.mkdir()
        (k2 / 'base.squashfs').touch()
        (k2 / 'writable.ext4').write_bytes(b'old overlay')
        return stock, k2

    def test_preflight_reserves_only_image_space_and_margin(self):
        stock, k2 = self.slot_roots()
        required = sum(ram.SIZES.values()) + (32 << 20)
        for slot, fallback in [('A', 'B'), ('B', 'A')]:
            roots = {slot: k2, fallback: stock}
            with patch.object(ram, 'inspect_root', side_effect=lambda name: nullcontext(roots[name])), \
                    patch.object(ram.shutil, 'disk_usage') as usage:
                usage.return_value.free = required + 1
                ram.check_installation(slot, fallback, self.stage)
                self.assertFalse((self.stage / 'previous-writable.ext4').exists())
                usage.return_value.free = required - 1
                with self.assertRaisesRegex(ValueError, 'Insufficient'):
                    ram.check_installation(slot, fallback, self.stage)

    def test_preflight_checks_both_slot_identities(self):
        stock, k2 = self.slot_roots()
        with patch.object(ram, 'inspect_root', side_effect=lambda name: nullcontext(stock if name == 'A' else k2)):
            with self.assertRaisesRegex(ValueError, 'Creality fallback'):
                ram.check_installation('A', 'B', self.stage)
            (k2 / 'writable.ext4').unlink()
            (k2 / 'writable.ext4').symlink_to('base.squashfs')
            with self.assertRaisesRegex(ValueError, 'K2 overlay'):
                ram.check_installation('B', 'A', self.stage)

    def test_damaged_second_member_stops_before_selection(self):
        archive = self.stage / 'firmware.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('boot.img', b'boot')
            z.writestr('rootfs.ext4', b'fake')
        os.chmod(archive, 0o600)
        self.target['sha256'] = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.target['files']['boot.img'] = hashlib.sha256(b'boot').hexdigest()
        with patch.object(ram, 'SIZES', {'boot.img': 4, 'rootfs.ext4': 4}), self.assertRaises(ValueError):
            ram.extract(self.stage, self.target)
        self.assertFalse((self.stage / 'pending.json').exists())

    def test_verifies_fallback_before_writing(self):
        storage = Mock()
        storage.default_slot.return_value = 'B'
        with self.assertRaises(ValueError):
            ram.install(storage, self.stage, self.target, 'B', 'B', Mock(), Mock())
        storage.write_and_verify.assert_not_called()

    def test_write_failure_leaves_stock_selected(self):
        storage = Mock()
        storage.default_slot.side_effect = ['B', 'A']
        storage.write_and_verify.side_effect = OSError('readback')
        trial = Mock()
        select = Mock()
        with self.assertRaises(OSError):
            ram.install(storage, self.stage, self.target, 'B', 'B', select, trial)
        select.assert_called_once_with('A')
        trial.assert_not_called()
        self.assertFalse((self.stage / 'verified.json').exists())

    def test_same_slot_readback_then_one_shot(self):
        for slot, fallback in [('A', 'B'), ('B', 'A')]:
            folder = self.stage / slot
            folder.mkdir(mode=0o700)
            actions = []
            storage = Mock()
            storage.default_slot.return_value = fallback
            storage.write_and_verify.side_effect = lambda dest, name, *_: actions.append((dest, name))
            ram.install(storage, folder, self.target, slot, fallback,
                        lambda arg: actions.append(('fallback', arg)), lambda arg: actions.append(('trial', arg)))
            self.assertEqual(actions, [('fallback', fallback), (slot, 'rootfs.ext4'), (slot, 'boot.img'), ('trial', slot)])
            self.assertTrue((folder / 'verified.json').exists())

    def test_trial_flag_updates_only_the_qualified_word(self):
        bank = self.stage / 'nvmem'
        initial = bytes(range(24)) + bytes(4) + bytes(range(28, 32))
        bank.write_bytes(initial)
        flag = ram.TrialFlag()
        with patch.dict(ram.BOOT, RTC_FLAG=self.stage / 'missing', read_rtc_flag=lambda: '0x0'), \
                patch.object(flag, 'bank', return_value=bank):
            flag.write_text('bootloader\n')
        self.assertEqual(bank.read_bytes(), initial[:24] + b'\x5f\0\0\0' + initial[28:])

    def test_trial_flag_refuses_pending_or_ambiguous_request(self):
        with patch.dict(ram.BOOT, read_rtc_flag=lambda: '0x5f'):
            with self.assertRaises(ValueError):
                ram.TrialFlag().write_text('bootloader\n')
        with patch.dict(ram.BOOT, RTC_FLAG=self.stage / 'missing', read_rtc_flag=lambda: '0x0',
                        rtc_nvmem_flag=lambda device: '0x0'):
            with self.assertRaises(ValueError):
                ram.TrialFlag().check()
