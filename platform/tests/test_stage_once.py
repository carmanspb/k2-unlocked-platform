"""Exercise developer staging decisions without opening printer devices."""
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / 'platform/slot-trial'
BOOT = runpy.run_path(str(ROOT / 'platform/services/platform/boot-selection'))
TEMPLATE = (ROOT / 'compatibility-check/runtime/stock-boot-template').read_text().strip()


class StageOnce(unittest.TestCase):
    def test_developer_boot_route_uses_ext4_and_preserves_the_default(self):
        for origin, target, root in (('A', 'B', 7), ('B', 'A', 6)):
            with self.subTest(origin=origin):
                stock = dict(bootcmd=BOOT['BOOT_COMMAND'], boot_normal=BOOT['NORMAL_ROUTE'],
                             boot_partition='boot' + origin, root_partition='rootfs' + origin,
                             boot_fastboot=BOOT['STOCK_FASTBOOT'], setargs_nand=TEMPLATE)
                route = BOOT['one_shot_route'](stock, target, 'developer', TEMPLATE)
                self.assertIn('boot' + target, route)
                self.assertIn(f'nand_root /dev/mmcblk0p{root}', route)
                self.assertIn('setenv rootfstype ext4', route)
                self.assertIn(f'k2_dev_origin={origin}', route)
                self.assertEqual(BOOT['selected'](dict(stock, boot_fastboot=route)), origin)
                with self.assertRaisesRegex(ValueError, 'inactive slot'):
                    BOOT['one_shot_route'](stock, origin, 'developer', TEMPLATE)

    def test_udisk_is_verified_with_the_running_kernels_device_number(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            verify = runpy.run_path(str(TOOLS / 'stage-once.py'))['verify_udisk']
        for major, minor in ((259, 6), (179, 14)):
            with self.subTest(device=(major, minor)):
                values = {'start': '2209792', 'size': '58861535',
                          'uevent': 'PARTNAME=UDISK', 'dev': f'{major}:{minor}'}
                stock = Mock()
                stock.read.side_effect = lambda path: values[Path(path).name]
                mount = Mock()
                mount.is_symlink.return_value = False
                mount.is_mount.return_value = True
                mount.stat.return_value.st_dev = os.makedev(major, minor)
                with patch.dict(verify.__globals__, UDISK=mount):
                    verify(stock)
                    mount.stat.return_value.st_dev = os.makedev(major, minor + 1)
                    with self.assertRaisesRegex(ValueError, 'must be mounted'):
                        verify(stock)

    def test_preflight_and_staging_reuse_the_inactive_target_and_order(self):
        for origin, target in (('A', 'B'), ('B', 'A')):
            with self.subTest(origin=origin), tempfile.TemporaryDirectory() as directory:
                with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
                    stage = runpy.run_path(str(TOOLS / 'stage-once.py'))['stage']
                namespace = stage.__globals__
                root = Path(directory)
                state = root / 'trial'
                values = {}
                layout = {'normal_slot': origin}
                candidates = [(name + target, root / name, 1, 'digest') for name in ('boot', 'rootfs')]
                history = Mock()
                transaction = Mock(write_payload=history.write)
                boot = {'one_shot_route': Mock(), 'STOCK_RUN_KEYS': (), 'arm_one_shot': history.arm}
                with patch.dict(namespace, STATE=state, UDISK=root, transaction=transaction,
                                inventory=Mock(return_value=(values, layout)),
                                payloads=Mock(return_value=candidates), idle=Mock(),
                                wifi_profile=Mock(return_value={'wpa_supplicant.conf': b'fixture'}),
                                stock_command=history.reboot), patch.object(namespace['os'], 'sync'):
                    stage(root, 'digest', boot, root / 'config', TEMPLATE, check=True)
                    self.assertFalse(state.exists())
                    self.assertEqual(history.mock_calls, [])
                    stage(root, 'digest', boot, root / 'config', TEMPLATE, check=False)
                self.assertEqual([call[0] for call in history.mock_calls], ['write', 'write', 'arm', 'reboot'])
                self.assertEqual([call.args[0] for call in history.mock_calls[:2]],
                                 ['boot' + target, 'rootfs' + target])
                self.assertEqual(history.arm.call_args.args[:2], (target, 'developer'))
                self.assertEqual((state / 'wifi/wpa_supplicant.conf').stat().st_mode & 0o777, 0o600)
