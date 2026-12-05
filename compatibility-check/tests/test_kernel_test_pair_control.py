# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Stock-only control with simulated partitions and no printer/network access."""
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

import test_kernel_test_pair_transaction as fixtures

load, ROOT = fixtures.load, fixtures.ROOT


class PairControl(fixtures.PairFixture, unittest.TestCase):
    def prepare_control_image(self, before):
        image = bytearray(b'c' * (self.storage.CHUNK + 4096))
        image[:4] = b'hsqs'
        struct.pack_into('<2H', image, 28, 4, 0)
        struct.pack_into('<Q', image, 40, len(image))
        self.image = self.root / 'rootfs.squashfs'
        self.image.write_bytes(image)
        self.image.chmod(0o600)
        self.image_hash = hashlib.sha256(image).hexdigest()
        (self.root / 'release.json').write_text(json.dumps({'files': {'rootfs.squashfs': self.image_hash}}))
        (self.root / 'pair_transaction.py').write_bytes((ROOT / 'shared/pair_transaction.py').read_bytes())
        self.receipt = {'accepted': True, 'purpose': self.control.PURPOSE, 'serial_number': before['serial_number'],
                        'rootfs_candidate_sha256': self.image_hash}

    def setUp(self):
        super().setUp()
        self.package = self.root
        self.base = load('control_baseline', 'baseline.py')
        self.boot_environment = b'opaque fixture environment'
        self.layouts = {}
        start = 2048
        for name, (minor, size) in self.storage.PAYLOADS.items():
            self.layouts['mmcblk0p' + str(minor)] = {'label': name, 'partition': str(minor), 'start': str(start),
                                                   'size': str(size // 512), 'dev': '179:' + str(minor), 'ro': '0'}
            start += size // 512
        self.capture = lambda: {'schema': 2, 'errors': [], 'model': 'Fixture K2 Plus', 'kernel': 'stock-fixture',
                                'serial_number': '00000000000001', 'root': '/dev/mmcblk0p6',
                                'network': {'wlan0': {'address': '02:00:00:00:00:01'}}, 'partitions': self.layouts,
                                'boot_settings': {'boot_partition': 'bootA', 'root_partition': 'rootfsA'},
                                'kernel_sha256': {name: digest for name, digest in self.tx.inventory_hashes().items()
                                                  if name.startswith('boot')}}
        before = self.capture()
        self.qualification = {'stock': before, 'normal_slot': 'A', 'stock_mac': '02:00:00:00:00:01'}
        def qualified(package, sample, allow_inactive_changes=False):
            self.assertEqual(sample['serial_number'], before['serial_number'])
            self.assertEqual(sample['root'], before['root'])
            self.assertEqual(sample['kernel_sha256']['bootA'], before['kernel_sha256']['bootA'])
            if not allow_inactive_changes:
                self.assertEqual(sample['kernel_sha256'], before['kernel_sha256'])
            return self.qualification
        legacy = SimpleNamespace(
            qualified_stock=qualified, idle=mock.Mock(),
            read_block=lambda *args: self.boot_environment,
            read_json=lambda path: json.loads(path.read_text()),
            set_environment=mock.Mock(side_effect=AssertionError('Boot environment write forbidden')),
            FLAG=mock.Mock(), subprocess=SimpleNamespace(Popen=mock.Mock(side_effect=AssertionError('Reboot forbidden'))))
        with mock.patch.dict(sys.modules, baseline=self.base, pair_storage=self.storage,
                             pair_transaction=self.tx, workflow=legacy):
            self.control = load('pair_control_test', 'pair_control.py')
        self.legacy = legacy
        location = mock.patch.object(self.control, 'check_location')
        location.start()
        self.addCleanup(location.stop)
        for patch in (mock.patch.object(self.base, 'capture', side_effect=lambda **kwargs: self.capture()),
                      mock.patch.object(self.storage, 'block_usage', return_value=({'179:6'}, set()))):
            patch.start()
            self.addCleanup(patch.stop)
        self.prepare_control_image(before)

    def begin(self):
        result = self.control.preflight(self.package, self.state)
        self.assertTrue(result['safe_to_trial'])
        self.base.save(self.state / 'consent.json', self.receipt)

    def assert_no_boot_or_environment_changes(self):
        self.legacy.set_environment.assert_not_called()
        self.legacy.FLAG.write_text.assert_not_called()
        self.legacy.subprocess.Popen.assert_not_called()

    def test_report_recovers_cleanup_after_last_marker_was_removed(self):
        self.begin()
        real_rmdir = Path.rmdir
        def interrupted(path):
            if path == self.state:
                raise OSError('Simulated final directory cleanup interruption')
            return real_rmdir(path)
        with mock.patch.object(Path, 'rmdir', side_effect=interrupted, autospec=True), self.assertRaises(OSError):
            self.control.start(self.package, self.state, self.receipt)
        self.assertTrue(self.state.exists())
        self.assertFalse(list(self.state.iterdir()))
        self.assertEqual(self.control.report(self.package, self.state), 0)
        self.assertFalse(self.state.exists())
        self.assert_originals()

    def test_declined_control_can_report_and_clean_metadata_without_payload_writes(self):
        result = self.control.preflight(self.package, self.state)
        self.assertTrue(result['safe_to_trial'])
        self.assertEqual(self.control.report(self.package, self.state), 1)
        self.assertFalse(self.state.exists())
        self.assertEqual(self.writes, [])
        self.assertEqual(json.loads((self.package / 'report.json').read_text())['status'], 'cancelled')
        self.assertFalse((self.package / 'pair-recovery.json').exists())

    def test_control_location_rejects_non_udisk_filesystem(self):
        # Exercise the real location guard; normal fixture runs patch it only to
        # keep all operations on temporary regular files.
        module = None
        with mock.patch.dict(sys.modules, baseline=self.base, pair_storage=self.storage,
                             pair_transaction=self.tx, workflow=self.legacy):
            module = load('control_location_test', 'pair_control.py')
        package = mock.MagicMock(spec=Path)
        package.is_relative_to.return_value = False
        q = {'stock': {'partitions': {'mmcblk0p14': {'label': 'UDISK', 'dev': '259:6'}}}}
        with mock.patch.object(self.tx, 'state_directory', return_value=package), \
                mock.patch.object(self.legacy, 'read_json', return_value=q):
            with self.assertRaisesRegex(ValueError, 'approved private UDISK'):
                module.check_location(package)
            package.is_relative_to.return_value = True
            package.stat.return_value.st_dev = os.makedev(179, 6)
            with self.assertRaisesRegex(ValueError, 'qualified UDISK filesystem'):
                module.check_location(package)
            package.stat.return_value.st_dev = os.makedev(259, 6)
            module.check_location(package)

    def test_stage_restore_and_cleanup_without_booting(self):
        self.begin()
        self.assertEqual(self.control.start(self.package, self.state, self.receipt), 0)
        self.assert_originals()
        self.assertFalse(self.state.exists())
        proof = json.loads((self.package / 'pair-recovery.json').read_text())
        report = json.loads((self.package / 'report.json').read_text())
        self.assertTrue(proof['qualified'])
        self.assertTrue(report['restoration_verified'])
        self.assertEqual(report['acknowledgment']['rootfs_candidate_sha256'], self.image_hash)
        self.assert_no_boot_or_environment_changes()

    def test_interrupted_stage_report_restores_but_does_not_qualify(self):
        self.begin()
        with fixtures.PairTransaction.fail_second_chunk(self, 'rootfsB'), self.assertRaises(OSError):
            self.control.start(self.package, self.state, self.receipt)
        self.assertTrue((self.state / 'pair-backup/rootfsB.backup').exists())
        self.assertEqual(self.control.report(self.package, self.state), 1)
        self.assert_originals()
        self.assertFalse(json.loads((self.package / 'pair-recovery.json').read_text())['qualified'])
        error = json.loads((self.package / 'report.json').read_text())['error']
        self.assertEqual(error['phase'], 'staging')
        self.assertEqual(error['type'], 'OSError')
        self.assertNotIn('message', error)
        import zipfile
        with zipfile.ZipFile(self.package / 'issue.zip') as archive:
            self.assertEqual(archive.namelist(), ['report.json'])
        self.assert_no_boot_or_environment_changes()

    def test_failed_restore_retains_backups_and_retry_does_not_hide_the_error(self):
        self.begin()
        real_write = self.tx.os.pwrite
        inode = self.files['rootfsB'].stat().st_ino
        def fail_restore(descriptor, data, offset):
            if len(self.writes) >= 4 and os.fstat(descriptor).st_ino == inode and offset >= self.storage.CHUNK:
                raise OSError('Simulated restore failure')
            return real_write(descriptor, data, offset)
        with mock.patch.object(self.tx.os, 'pwrite', side_effect=fail_restore), self.assertRaises(OSError):
            self.control.start(self.package, self.state, self.receipt)
        self.assertTrue((self.state / 'pair-backup/rootfsB.backup').exists())
        self.assertEqual(self.control.report(self.package, self.state), 1)
        self.assert_originals()
        proof = json.loads((self.package / 'pair-recovery.json').read_text())
        self.assertFalse(proof['qualified'])
        self.assertEqual(json.loads((self.package / 'report.json').read_text())['error']['phase'], 'restoration')

    def test_cleanup_retry_uses_durable_proof_when_some_backups_are_already_removed(self):
        self.begin()
        def interrupted(state):
            (state / 'control-env.json').unlink()
            (state / 'pair-backup/rootfsB.backup').unlink()
            raise OSError('Simulated cleanup interruption')
        with mock.patch.object(self.control, 'cleanup', side_effect=interrupted), self.assertRaises(OSError):
            self.control.start(self.package, self.state, self.receipt)
        self.assertTrue((self.state / 'control-restoration-complete.json').exists())
        self.assert_originals()
        self.assertEqual(self.control.report(self.package, self.state), 0)
        self.assertFalse(self.state.exists())
        self.assert_no_boot_or_environment_changes()

    def test_environment_change_blocks_recovery_and_retains_backups(self):
        self.begin()
        with fixtures.PairTransaction.fail_second_chunk(self, 'rootfsB'), self.assertRaises(OSError):
            self.control.start(self.package, self.state, self.receipt)
        self.boot_environment = b'externally changed environment'
        writes = list(self.writes)
        with self.assertRaisesRegex(ValueError, 'Boot environment changed'):
            self.control.report(self.package, self.state)
        self.assertEqual(writes, self.writes)
        self.assertTrue((self.state / 'pair-backup/rootfsB.backup').exists())

    def test_declined_or_different_payload_consent_never_writes(self):
        self.begin()
        for changed in ({'accepted': False}, {'rootfs_candidate_sha256': 'f' * 64}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.control.start(self.package, self.state, dict(self.receipt, **changed))
        self.assertEqual(self.writes, [])
        self.assert_originals()
