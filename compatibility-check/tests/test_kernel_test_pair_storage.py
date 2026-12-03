# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Paired-backup corruption and interruption tests; never open a real block node."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('pair_storage', ROOT / 'shared/pair_storage.py')
storage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(storage)


class BoundedInput(io.BytesIO):
    def read(self, size=-1):
        if not 0 < size <= storage.CHUNK:
            raise AssertionError('Unbounded partition read')
        return super().read(size)


class PairStorage(unittest.TestCase):
    def test_write_handle_for_original_pair_is_rejected_before_open(self):
        for normal in ('A', 'B'):
            for name in ('boot' + normal, 'rootfs' + normal):
                with self.subTest(normal=normal, name=name), mock.patch.object(storage.os, 'open') as opened:
                    with self.assertRaisesRegex(ValueError, 'original/default'):
                        storage.block_open(name, normal_slot=normal)
                    opened.assert_not_called()

    def test_mount_swap_and_holder_inventory_fails_closed(self):
        values = {'/proc/self/mountinfo': '1 0 179:6 / /rom ro - squashfs /dev/root ro\n',
                  '/proc/swaps': 'Filename Type Size Used Priority\n/dev/zram0 partition 100 0 -2\n'}
        stock = mock.Mock()
        stock.read.side_effect = lambda path, limit: values[path]
        stock.paths.side_effect = lambda pattern: [] if pattern == '/sys/class/block/mmcblk0/holders/*' else [Path('/sys/class/block/mmcblk0p7/holders/dm-0')]
        self.assertEqual(storage.block_usage(stock), ({'179:6'}, {'mmcblk0p7'}))
        values['/proc/swaps'] += '/dev/mmcblk0p7 partition 100 0 -2\n'
        with self.assertRaisesRegex(ValueError, 'swap'):
            storage.block_usage(stock)
        values['/proc/swaps'] = 'Filename Type Size Used Priority\n'
        values['/proc/self/mountinfo'] = 'truncated'
        with self.assertRaisesRegex(ValueError, 'mount inventory'):
            storage.block_usage(stock)

    def test_layout_excludes_active_mounted_held_and_changed_targets(self):
        layout = {}
        start = 2048
        for label, (minor, size) in storage.PAYLOADS.items():
            layout['mmcblk0p' + str(minor)] = {'partition': str(minor), 'start': str(start),
                'size': str(size // 512), 'dev': '179:' + str(minor), 'label': label}
            start += size // 512
        layout['mmcblk0p10'] = {'partition': '10', 'start': str(start), 'size': '524288',
                               'dev': '259:2', 'label': 'rootfs_data'}
        for normal in ('A', 'B'):
            active_root = '/dev/mmcblk0p' + str(storage.PAYLOADS['rootfs' + normal][0])
            settings = {'boot_partition': 'boot' + normal, 'root_partition': 'rootfs' + normal}
            active_mount = {'179:' + str(storage.PAYLOADS['rootfs' + normal][0])}
            result = storage.qualify_layout(layout, layout, normal, active_root, settings, active_mount, set())
            self.assertEqual(result['inactive_payloads'], list(storage.pair(normal)))
            inactive = storage.pair(normal)[1]
            minor = storage.PAYLOADS[inactive][0]
            for mounts, holders in ((active_mount | {'179:' + str(minor)}, set()), (active_mount, {'mmcblk0p' + str(minor)})):
                with self.subTest(normal=normal, mounts=mounts, holders=holders), self.assertRaisesRegex(ValueError, 'mounted or held'):
                    storage.qualify_layout(layout, layout, normal, active_root, settings, mounts, holders)
            with self.assertRaises(ValueError):
                storage.qualify_layout(layout, layout, normal, '/dev/mmcblk0p99', settings, set(), set())
        altered = json.loads(json.dumps(layout))
        altered['mmcblk0p7']['start'] = str(int(altered['mmcblk0p7']['start']) + 1)
        with self.assertRaises(ValueError):
            storage.qualify_layout(altered, layout, 'A', '/dev/mmcblk0p6',
                                   {'boot_partition': 'bootA', 'root_partition': 'rootfsA'}, set(), set())

    def test_streaming_checks_exact_size_and_short_backup_writes(self):
        data = b'kernel-rootfs' * storage.CHUNK
        copied = io.BytesIO()
        self.assertEqual(storage.stream_digest(BoundedInput(data), len(data), copied),
                         hashlib.sha256(data).hexdigest())
        self.assertEqual(copied.getvalue(), data)
        for wrong_size in (len(data) - 1, len(data) + 1):
            with self.subTest(size=wrong_size), self.assertRaises(ValueError):
                storage.stream_digest(BoundedInput(data), wrong_size)
        with self.assertRaises(ValueError):
            storage.stream_digest(BoundedInput(data), len(data), mock.Mock(write=lambda block: 0))

    def test_slot_selection_never_includes_default_payloads(self):
        self.assertEqual(storage.pair('A'), ('bootB', 'rootfsB'))
        self.assertEqual(storage.pair('B'), ('bootA', 'rootfsA'))
        with self.assertRaises(ValueError):
            storage.pair('C')
        with self.assertRaises(ValueError):
            storage.block_open('env')

    def test_pair_requires_two_independently_read_backups_and_private_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data = {'bootB': b'kernel' * 30000, 'rootfsB': b'rootfs' * 60000}
            payloads = {name: (index + 5, len(value)) for index, (name, value) in enumerate(data.items())}
            sources = {}
            for name, value in data.items():
                sources[name] = root / (name + '.source')
                sources[name].write_bytes(value)
            opener = lambda name: os.open(sources[name], os.O_RDONLY)
            hashes = {name: hashlib.sha256(value).hexdigest() for name, value in data.items()}
            with mock.patch.object(storage, 'PAYLOADS', payloads), mock.patch.object(storage, 'block_open', side_effect=opener) as opened:
                receipt = storage.backup_pair(root / 'backup', 'A', '0123456789abcd', '0' * 64, hashes)
                self.assertEqual(opened.call_count, 4)
                self.assertEqual(storage.verify_pair(root / 'backup', 'A', '0123456789abcd', '0' * 64), receipt)
                for slot, serial, layout in (('B', '0123456789abcd', '0' * 64),
                                              ('A', 'ffffffffffffff', '0' * 64),
                                              ('A', '0123456789abcd', '1' * 64)):
                    with self.subTest(slot=slot, serial=serial, layout=layout), self.assertRaises(ValueError):
                        storage.verify_pair(root / 'backup', slot, serial, layout)
                self.assertEqual({entry['name'] for entry in receipt['payloads']}, set(data))
                self.assertEqual(json.loads((root / 'backup/verified.json').read_text()), receipt)
                for name in data:
                    path = root / 'backup' / (name + '.backup')
                    self.assertEqual(path.read_bytes(), data[name])
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                with self.assertRaises(FileExistsError):
                    storage.backup_pair(root / 'backup', 'A', '0123456789abcd', '0' * 64, hashes)
                target = root / 'backup/rootfsB.backup'
                target.write_bytes(b'changed')
                with self.assertRaises(ValueError):
                    storage.file_digest(target, len(data['rootfsB']))
                with self.assertRaises(ValueError):
                    storage.verify_pair(root / 'backup', 'A', '0123456789abcd', '0' * 64)

    def test_failed_second_payload_retains_first_backup_without_verified_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'source'
            source.write_bytes(b'abc')
            hashes = {'bootB': hashlib.sha256(b'abc').hexdigest(), 'rootfsB': 'f' * 64}
            with mock.patch.object(storage, 'PAYLOADS', {'bootB': (5, 3), 'rootfsB': (7, 3)}), \
                    mock.patch.object(storage, 'block_open', side_effect=lambda name: os.open(source, os.O_RDONLY)):
                with self.assertRaises(ValueError):
                    storage.backup_pair(root / 'backup', 'A', '0123456789abcd', '0' * 64, hashes)
            self.assertEqual((root / 'backup/bootB.backup').read_bytes(), b'abc')
            self.assertTrue((root / 'backup/rootfsB.backup').is_file())
            self.assertFalse((root / 'backup/verified.json').exists())

    def test_symlink_and_public_backup_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / 'target'
            target.write_bytes(b'abc')
            target.chmod(0o600)
            link = root / 'link'
            link.symlink_to(target)
            with self.assertRaises(OSError):
                storage.file_digest(link, 3)
            target.chmod(0o644)
            with self.assertRaises(ValueError):
                storage.file_digest(target, 3)
