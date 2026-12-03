# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Offline tests for the developer-only boot transaction."""
import importlib.util
import io
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'platform/diagnostics/bootstrap.py'
spec = importlib.util.spec_from_file_location('developer_bootstrap', SCRIPT)
bootstrap = importlib.util.module_from_spec(spec)
with (patch.object(sys, 'path', [str(SCRIPT.parent), *sys.path]),
      patch.object(sys, 'dont_write_bytecode', sys.dont_write_bytecode)):
    spec.loader.exec_module(bootstrap)


class DeveloperBootstrap(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.package = Path(temporary.name)
        self.images = {'bootB': (self.package / 'boot.img', 16, 'boot'),
                       'rootfsB': (self.package / 'rootfs.ext4', 32, 'root')}
        self.normal = {'boot_fastboot': 'fastboot', 'boot_partition': 'bootA',
                       'root_partition': 'rootfsA'}
        self.settings = dict(self.normal)
        self.original = {'bootA': 'a-kernel', 'rootfsA': 'a-root'}
        self.current = {'serial_number': '12345678901234'}
        self.layout = {'layout_sha256': 'geometry', 'normal_slot': 'A'}
        self.flag = Mock()
        self.flag.read_text.return_value = '0x5f'
        self.journal = dict(environment=self.normal, original=self.original,
                            serial_number=self.current['serial_number'], layout=self.layout)

    def patch(self, target, name, **kwargs):
        patcher = patch.object(target, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def mock_staging(self):
        self.patch(bootstrap, 'candidates', return_value=self.images)
        self.patch(bootstrap.stock, 'read_json', return_value={'stock_mac': 'fixture'})
        self.patch(bootstrap, 'verify_stock', side_effect=lambda *args: (self.current, dict(self.settings), self.layout))
        self.patch(bootstrap.pair_workflow, 'route')
        self.patch(bootstrap.control, 'env_hashes')
        self.patch(bootstrap.stock, 'set_environment', side_effect=self.settings.update)
        self.patch(bootstrap.stock, 'FLAG', new=self.flag)
        self.patch(bootstrap.pair_recovery, 'verify')
        self.patch(bootstrap.transaction, 'inventory_hashes', return_value=self.original)
        self.write = self.patch(bootstrap.transaction, 'write_payload')
        self.save = self.patch(bootstrap.transaction, 'save')
        self.patch(bootstrap, 'payload_hash', side_effect={**self.original, 'bootB': 'boot', 'rootfsB': 'root'}.__getitem__)
        self.patch(bootstrap.os, 'sync')
        self.reboot = self.patch(bootstrap.subprocess, 'Popen')

    def test_inventory_reports_placement_without_granting_recovery_qualification(self):
        hashes = dict(bootA='boot-a', bootB='boot-b', rootfsA='root-a', rootfsB='root-b')
        observed = dict(errors=[], model='fixture Plus', kernel='fixture', serial_number='private',
                        root='/dev/mmcblk0p6', boot_settings=self.normal,
                        kernel_sha256=hashes, partitions={'mmcblk0p8': {'label': 'UDISK'}})
        self.patch(bootstrap.baseline, 'capture', return_value=observed)
        self.patch(bootstrap.stock, 'environment', return_value=self.normal)
        self.patch(bootstrap.storage, 'block_usage', return_value=({'179:6'}, set()))
        self.patch(bootstrap.storage, 'qualify_layout', return_value=self.layout)
        self.patch(bootstrap.transaction, 'inventory_hashes', return_value=hashes)
        self.patch(bootstrap.control, 'env_hashes', return_value={'env': 'digest'})
        self.patch(bootstrap.pair_workflow, 'stock_tree_fingerprint', return_value='tree')
        self.patch(bootstrap.stock, 'FLAG', new=self.flag)
        self.flag.read_text.return_value = '0x0'
        result = bootstrap.inventory()
        self.assertFalse(result['recovery_qualified'])
        self.assertEqual(result['udisk'], 'mmcblk0p8')
        self.assertEqual(result['payload_sha256'], hashes)
        self.flag.write_text.assert_not_called()

    def test_selectors_and_running_root_must_agree_in_both_directions(self):
        for slot, candidate in (('A', 'B'), ('B', 'A')):
            selectors = dict(boot_partition='boot' + slot, root_partition='rootfs' + slot)
            current = dict(boot_settings=selectors, root='/dev/mmcblk0p' + str(bootstrap.ROOT_PARTITIONS[slot]))
            self.assertEqual(bootstrap.confirmed_slot(current, selectors), slot)
            self.assertEqual(bootstrap.storage.pair(slot), ('boot' + candidate, 'rootfs' + candidate))
            current['root'] = '/dev/mmcblk0p' + str(bootstrap.ROOT_PARTITIONS[candidate])
            with self.assertRaisesRegex(ValueError, 'Running root differs'):
                bootstrap.confirmed_slot(current, selectors)

    def test_mixed_selectors_and_unqualified_reverse_route_are_rejected(self):
        current = dict(errors=[], boot_settings=dict(boot_partition='bootB', root_partition='rootfsA'),
                       root='/dev/mmcblk0p7')
        with self.assertRaisesRegex(ValueError, 'do not identify the same slot'):
            bootstrap.confirmed_slot(current)
        current['boot_settings']['root_partition'] = 'rootfsB'
        self.patch(bootstrap.baseline, 'capture', return_value=current)
        self.patch(bootstrap.stock, 'environment', return_value=current['boot_settings'])
        qualification = self.patch(bootstrap.stock, 'qualified_stock')
        with self.assertRaisesRegex(ValueError, 'No qualified one-time boot'):
            bootstrap.verify_stock(self.package)
        qualification.assert_not_called()

    def test_bundle_check_does_not_stage_or_arm(self):
        self.mock_staging()
        bootstrap.check_bundle(self.package, 'review')
        self.write.assert_not_called()
        self.save.assert_not_called()
        bootstrap.stock.set_environment.assert_not_called()
        self.flag.write_text.assert_not_called()

    def test_arms_after_two_inactive_writes_without_scheduling_reboot(self):
        self.mock_staging()
        self.patch(bootstrap.stock_wifi, 'files', return_value={})
        self.patch(bootstrap.stock_wifi, 'provision')
        bootstrap.arm(self.package, 'review', self.package / 'radio')
        self.assertEqual([call.args[:2] for call in self.write.call_args_list], [('bootB', 'A'), ('rootfsB', 'A')])
        self.save.assert_called_once()
        self.flag.write_text.assert_called_once_with('bootloader\n')
        self.reboot.assert_not_called()

    def test_failed_second_write_and_missing_proof_do_not_arm(self):
        self.mock_staging()
        self.patch(bootstrap.stock_wifi, 'files', return_value={})
        self.patch(bootstrap.stock_wifi, 'provision')
        bootstrap.pair_recovery.verify.side_effect = ValueError('No proof')
        with self.assertRaisesRegex(ValueError, 'No proof'):
            bootstrap.arm(self.package, 'review', self.package / 'radio')
        self.write.assert_not_called()
        self.save.assert_not_called()
        bootstrap.pair_recovery.verify.side_effect = None
        self.write.side_effect = [None, OSError('Mock write failure')]
        with self.assertRaisesRegex(ValueError, 'Slot B staging failed'):
            bootstrap.arm(self.package, 'review', self.package / 'radio')
        bootstrap.stock.set_environment.assert_not_called()
        self.flag.write_text.assert_not_called()

    def test_changed_readback_blocks_the_one_time_request(self):
        self.mock_staging()
        self.patch(bootstrap.stock_wifi, 'files', return_value={})
        self.patch(bootstrap.stock_wifi, 'provision')
        bootstrap.payload_hash.side_effect = {**self.original, 'bootB': 'boot', 'rootfsB': 'changed'}.__getitem__
        with self.assertRaisesRegex(ValueError, 'Slot B readback changed'):
            bootstrap.arm(self.package, 'review', self.package / 'radio')
        bootstrap.stock.set_environment.assert_not_called()
        self.flag.write_text.assert_not_called()

    def test_cancel_routes_pending_request_to_a_without_clearing_journal(self):
        journal = self.package / bootstrap.JOURNAL
        journal.touch()
        self.patch(bootstrap.transaction, 'load', return_value=self.journal)
        self.patch(bootstrap, 'verify_stock', return_value=(self.current, self.normal, self.layout))
        self.patch(bootstrap, 'payload_hash', side_effect=self.original.__getitem__)
        self.patch(bootstrap.stock, 'set_environment', side_effect=self.settings.update)
        self.patch(bootstrap.stock, 'environment', side_effect=lambda: self.settings)
        self.patch(bootstrap.os, 'sync')
        bootstrap.recover_environment(self.package, cancel=True)
        bootstrap.verify_stock.assert_called_once_with(self.package, self.normal, request_flag='0x5f')
        bootstrap.stock.set_environment.assert_called_once_with({'boot_fastboot': 'run boot_normal'})
        self.assertTrue(journal.exists())

    def test_cleanup_only_restores_handlers_and_removes_journal(self):
        journal = self.package / bootstrap.JOURNAL
        journal.touch()
        self.patch(bootstrap.transaction, 'load', return_value=self.journal)
        self.patch(bootstrap, 'verify_stock', return_value=(self.current, self.normal, self.layout))
        self.patch(bootstrap, 'payload_hash', side_effect=self.original.__getitem__)
        self.patch(bootstrap.stock, 'set_environment')
        self.patch(bootstrap.stock, 'environment', return_value=self.normal)
        self.patch(bootstrap.transaction, 'write_payload')
        self.patch(bootstrap.os, 'sync')
        bootstrap.recover_environment(self.package)
        self.assertFalse(journal.exists())
        bootstrap.transaction.write_payload.assert_not_called()

    def test_selects_only_the_associated_stock_wifi_credential(self):
        config = (b'network={\n ssid="somewhere-else"\n psk="test-passphrase"\n}\n'
                  b'network={\n ssid="active-network"\n psk="test-passphrase"\n}\n')
        prepared = bootstrap.stock_wifi.network_config(config, b'active-network', b'US')
        self.assertIn(b'ssid=' + b'active-network'.hex().encode(), prepared)
        self.assertNotIn(b'test-passphrase', prepared)
        self.assertNotIn(b'somewhere-else', prepared)
        with self.assertRaisesRegex(ValueError, 'one unique credential'):
            bootstrap.stock_wifi.network_config(config, b'unknown', b'US')
        with self.assertRaisesRegex(ValueError, 'one unique credential'):
            bootstrap.stock_wifi.network_config(config + config, b'active-network', b'US')

    def test_ext4_geometry_checks_disk_size_and_superblock(self):
        image = bytearray(2048)
        image[1080:1082] = b'\x53\xef'
        struct.pack_into('<I', image, 1028, 300 * 1024)
        bootstrap.ext4_image(io.BytesIO(image), 300 * 1024 * 1024)
        with self.assertRaises(ValueError):
            bootstrap.ext4_image(io.BytesIO(image), 299 * 1024 * 1024)
