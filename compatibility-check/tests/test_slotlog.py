# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise the native bounded writer on disposable files, never block devices."""
import fcntl
import importlib.util
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('slotlog', ROOT / 'compatibility-check/developer/slot-log.py')
slotlog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(slotlog)
spec = importlib.util.spec_from_file_location('prepare', ROOT / 'compatibility-check/support/prepare-diagnostic.py')
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


@unittest.skipUnless(shutil.which('gcc'), 'native C compiler required')
class SlotLog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.binary = Path(cls.build.name) / 'k2-slotlog'
        subprocess.run(['gcc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-o', str(cls.binary), str(ROOT / 'compatibility-check/runtime/diagnostic/slotlog.c')], check=True)
        tree = bytearray(64)
        struct.pack_into('>II', tree, 0, 0xd00dfeed, len(tree))
        cls.original = prepare.boot_image(b'kernel-fixture' * 100, bytes(tree), 'k2-plus')
        cls.armed = slotlog.arm(cls.original)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / 'slot.img'
        self.path.write_bytes(self.armed)
        self.path.chmod(0o600)

    def run_writer(self, payload=b'diagnostic-init-started\nkernel-release-fixture\n', path=None):
        return subprocess.run([str(self.binary), '--fixture', str(path or self.path)],
                              input=payload, capture_output=True, timeout=15)

    def refused(self, payload=b'fixture snapshot\n', path=None):
        before = self.path.read_bytes()
        result = self.run_writer(payload, path)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.path.read_bytes(), before)
        return result

    def test_roundtrip_preserves_boot_prefix_and_marker(self):
        payload = b'init-entered\nkernel-release-fixture\n' + bytes(range(256)) * 80
        self.assertEqual(self.run_writer(payload).returncode, 0)
        after = self.path.read_bytes()
        self.assertEqual(after[:slotlog.OFFSET + slotlog.PAGE], self.armed[:slotlog.OFFSET + slotlog.PAGE])
        self.assertEqual(slotlog.recover(after), payload)
        self.assertEqual(len(after), slotlog.SLOT_SIZE)

    def test_two_phase_journal_retains_early_and_final_independently(self):
        self.path.write_bytes(slotlog.arm(self.original, journal=True))
        self.assertEqual(self.run_writer(b'early checkpoint\n').returncode, 0)
        early_image = self.path.read_bytes()
        result = subprocess.run([str(self.binary), '--fixture', str(self.path), 'final'],
                                input=b'final inventory and completion\n', capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        image = self.path.read_bytes()
        self.assertEqual(slotlog.recover(image), b'early checkpoint\n')
        self.assertEqual(slotlog.recover_record(image, final=True), b'final inventory and completion\n')
        midpoint = slotlog.OFFSET + slotlog.WINDOW // 2
        self.assertEqual(image[:midpoint], early_image[:midpoint])
        result = subprocess.run([str(self.binary), '--fixture', str(self.path), 'final'],
                                input=b'overwrite', capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.path.read_bytes(), image)

    def test_incomplete_final_does_not_hide_early_checkpoint(self):
        self.path.write_bytes(slotlog.arm(self.original, journal=True))
        self.assertEqual(self.run_writer(b'early checkpoint\n').returncode, 0)
        data = bytearray(self.path.read_bytes())
        data[slotlog.OFFSET + slotlog.WINDOW // 2] = 1
        self.assertEqual(slotlog.recover(data), b'early checkpoint\n')
        with self.assertRaises(ValueError):
            slotlog.recover_record(data, final=True)

    def test_writer_refuses_unarmed_stock_image(self):
        self.path.write_bytes(self.original)
        self.refused()

    def test_preparation_refuses_nonzero_tail(self):
        data = bytearray(self.original)
        data[-1] = 1
        with self.assertRaises(ValueError):
            slotlog.arm(data)

    def test_preparation_refuses_boot_payload_overlap(self):
        data = bytearray(self.original)
        struct.pack_into('<I', data, 8, slotlog.OFFSET)
        with self.assertRaises(ValueError):
            slotlog.arm(data)

    def test_existing_record_cannot_be_overwritten(self):
        self.assertEqual(self.run_writer().returncode, 0)
        self.refused()

    def test_empty_and_oversized_input_write_nothing(self):
        for payload in (b'', bytes(slotlog.CAPACITY + 1)):
            with self.subTest(size=len(payload)):
                self.refused(payload)

    def test_maximum_payload_fits_exactly(self):
        payload = b'x' * slotlog.CAPACITY
        self.assertEqual(self.run_writer(payload).returncode, 0)
        self.assertEqual(slotlog.recover(self.path.read_bytes()), payload)

    def test_prefix_mutation_refused(self):
        data = bytearray(self.armed)
        data[4096] ^= 1
        self.path.write_bytes(data)
        self.refused()
        with self.assertRaises(ValueError):
            slotlog.validate_guard(data)

    def test_guard_corruption_refused(self):
        for offset in (0, 20, 64, 100):
            with self.subTest(offset=offset):
                data = bytearray(self.armed)
                data[slotlog.OFFSET + offset] ^= 1
                self.path.write_bytes(data)
                self.refused()

    def test_interrupted_payload_is_not_reused(self):
        data = bytearray(self.armed)
        data[slotlog.OFFSET + 2 * slotlog.PAGE] = 1
        self.path.write_bytes(data)
        self.refused()
        with self.assertRaises(ValueError):
            slotlog.recover(data)

    def test_interrupted_zero_payload_reservation_is_not_reused(self):
        data = bytearray(self.armed)
        offset = slotlog.OFFSET + slotlog.PAGE
        data[offset:offset + 16] = b'K2LOGWRITINGv1'.ljust(16, b'\0')
        self.path.write_bytes(data)
        self.refused()
        with self.assertRaises(ValueError):
            slotlog.recover(data)

    def test_torn_commit_and_payload_corruption_rejected(self):
        self.assertEqual(self.run_writer().returncode, 0)
        data = self.path.read_bytes()
        for offset in (slotlog.OFFSET + slotlog.PAGE, slotlog.OFFSET + slotlog.PAGE + 16,
                       slotlog.OFFSET + slotlog.PAGE + 100, slotlog.OFFSET + 2 * slotlog.PAGE):
            with self.subTest(offset=offset):
                damaged = bytearray(data)
                damaged[offset] ^= 1
                with self.assertRaises(ValueError):
                    slotlog.recover(damaged)

    def test_symlink_hardlink_public_mode_and_wrong_size_refused(self):
        link = self.path.with_name('link.img')
        link.symlink_to(self.path)
        self.refused(path=link)
        link.unlink()
        os.link(self.path, link)
        self.refused()
        link.unlink()
        self.path.chmod(0o644)
        self.refused()
        self.path.chmod(0o600)
        with self.path.open('r+b') as output:
            output.truncate(slotlog.SLOT_SIZE - 1)
        self.refused()

    def test_fixture_mode_rejects_device_node(self):
        self.refused(path=Path('/dev/null'))

    def test_exclusive_writer_required(self):
        with self.path.open('r+b') as locked:
            fcntl.flock(locked, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.refused()

    def test_production_mode_refuses_missing_boot_flag(self):
        if 'k2_slot_log=1' in Path('/proc/cmdline').read_text().split():
            self.skipTest('host unexpectedly has diagnostic boot flag')
        result = subprocess.run([str(self.binary), 'record'], input=b'x', capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'explicit B-tail boot flag', result.stderr)

    def test_host_tools_refuse_links_and_never_overwrite(self):
        self.assertEqual(slotlog.local_image(self.path), self.armed)
        with self.assertRaises(FileExistsError):
            slotlog.save_new(self.path, b'overwrite')
        link = self.path.with_name('link.img')
        link.symlink_to(self.path)
        with self.assertRaises(OSError):
            slotlog.local_image(link)
        self.assertEqual(self.path.read_bytes(), self.armed)
