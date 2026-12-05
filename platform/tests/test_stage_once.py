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
BOOT = runpy.run_path(str(ROOT / 'platform/update/boot-selection'))
TEMPLATE = (ROOT / 'compatibility-check/runtime/stock-boot-template').read_text().strip()


class StageOnce(unittest.TestCase):
    def test_stock_wifi_uses_the_reference_radio_firmware_and_calibration(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            wifi_profile = runpy.run_path(str(TOOLS / 'stage-once.py'))['wifi_profile']
        namespace = wifi_profile.__globals__
        firmware = Path('/lib/firmware/fw_bcm43456c5_ag.bin')
        calibration = Path('/lib/firmware/nvram_ap6256.txt')
        inputs = {namespace['STOCK_CONFIG']: b'country=US\n',
                  firmware: b'firmware', calibration: b'# AP6256_NVRAM\nmacaddr=old\nboardrev=1\n'}
        stock = Mock()
        stock.read.side_effect = ['02:00:00:00:00:01', '']
        with (patch.object(Path, 'exists', return_value=True),
              patch.object(Path, 'is_file', autospec=True, side_effect=inputs.__contains__),
              patch.object(namespace['shutil'], 'which', return_value='/usr/sbin/iw'),
              patch.object(namespace['subprocess'], 'run',
                           return_value=Mock(stdout=b'Connected to fixture\n\tSSID: fixture\n')),
              patch.dict(namespace, read_private=lambda path, limit: inputs[path],
                         network_config=Mock(return_value=b'network'),
                         stock_command=Mock(return_value='US (US/34) fixture\n'))):
            seeds = wifi_profile(stock)
        self.assertEqual(seeds['brcmfmac43456-sdio.bin'], b'firmware')
        self.assertEqual(seeds['country'], b'US\n')
        self.assertIn(b'country\0', seeds['radio-country.get'])
        self.assertIn(b'US\0\0', seeds['radio-country.expected'])
        self.assertIn(b'iface wlan0 inet dhcp', seeds['interfaces'])
        self.assertIn(b'boardrev=1\nmacaddr=02:00:00:00:00:01\nccode=US\nregrev=34\n',
                      seeds['brcmfmac43456-sdio.txt'])

    def test_cleanup_preserves_a_modified_staged_profile(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            stage = runpy.run_path(str(TOOLS / 'stage-once.py'))['stage']
        wifi = stage.__globals__['stock_wifi']
        seeds = {'country': b'US\n', 'interfaces': b'fixture\n'}
        with tempfile.TemporaryDirectory() as directory:
            udisk = Path(directory)
            wifi.publish_staged_profile(udisk, seeds)
            profile = wifi.staged_profile(udisk)
            record = wifi.fingerprints(seeds)
            (profile / 'country').write_bytes(b'GB\n')
            with self.assertRaisesRegex(ValueError, 'profile changed'):
                wifi.clean_staged_profile(udisk, record)
            self.assertEqual(set(path.name for path in profile.iterdir()), set(seeds))
            (profile / 'country').write_bytes(seeds['country'])
            wifi.clean_staged_profile(udisk, record)
            self.assertFalse(profile.exists())

    def test_alpine_wifi_reads_broadcom_country_without_stock_wl(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            wifi_profile = runpy.run_path(str(TOOLS / 'stage-once.py'))['wifi_profile']
        namespace = wifi_profile.__globals__
        stock_wifi = namespace['stock_wifi']
        country_files = stock_wifi.radio_country_files(b'US', b'US', 34)
        firmware = Path('/lib/firmware/brcm')
        inputs = {Path('/run/k2-unlocked/wpa_supplicant.conf'): b'country=US\n',
                  **{firmware / name: b'firmware' for name in namespace['RADIO_FILES']}}
        stock = Mock()
        stock.read.side_effect = ['02:00:00:00:00:01', '']

        def run(args, **_kwargs):
            if args[-1] == 'link':
                return Mock(stdout=b'Connected to fixture\n\tSSID: fixture\n')
            self.assertEqual(args[3:7], ['vendor', 'recvbin', '0x001018', '0x1'])
            self.assertEqual(Path(args[-1]).read_bytes(), country_files['radio-country.get'])
            return Mock(stdout=country_files['radio-country.expected'])

        with (patch.object(Path, 'exists', return_value=True),
              patch.object(Path, 'is_file', autospec=True, side_effect=inputs.__contains__),
              patch.object(namespace['shutil'], 'which',
                           side_effect=lambda name, **_: '/usr/sbin/iw' if name == 'iw' else None),
              patch.object(namespace['subprocess'], 'run', side_effect=run),
              patch.dict(namespace, read_private=lambda path, limit: inputs[path],
                         network_config=Mock(return_value=b'network'),
                         stock_command=Mock(side_effect=AssertionError('stock-only command')))):
            seeds = wifi_profile(stock)
        self.assertEqual(seeds['radio-country.expected'], country_files['radio-country.expected'])
        self.assertEqual(seeds['brcmfmac43456-sdio.bin'], b'firmware')

    def test_developer_boot_route_uses_ext4_and_preserves_the_default(self):
        for origin, target, root in (('A', 'B', 7), ('B', 'A', 6)):
            with self.subTest(origin=origin):
                stock = dict(bootcmd=BOOT['BOOT_COMMAND'], boot_normal=BOOT['NORMAL_ROUTE'],
                             boot_partition='boot' + origin, root_partition='rootfs' + origin,
                             boot_fastboot=BOOT['STOCK_FASTBOOT'], setargs_nand=TEMPLATE)
                route = BOOT['one_shot_route'](stock, target, 'developer', TEMPLATE, stock_run=True)
                self.assertIn('boot' + target, route['k2_compat_load'])
                self.assertIn(f'nand_root /dev/mmcblk0p{root}', route['k2_compat_boot'])
                self.assertIn('setenv rootfstype ext4', route['k2_compat_boot'])
                self.assertIn(f'k2_dev_origin={origin}', route['k2_compat_boot'])
                self.assertEqual(BOOT['selected'](dict(stock, **route)), origin)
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

    def test_boot_staged_verifies_both_devices_without_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
                stage = runpy.run_path(str(TOOLS / 'stage-once.py'))['stage']
            namespace = stage.__globals__
            root = Path(directory)
            payload = root / 'staged'
            payload.write_bytes(b'image')
            digest = namespace['hashlib'].sha256(b'image').hexdigest()
            values, layout = {}, {'normal_slot': 'B'}
            candidates = [(name + 'A', root / name, 5, digest) for name in ('boot', 'rootfs')]
            transaction = Mock()
            read = Mock(side_effect=lambda name: os.open(payload, os.O_RDONLY))
            boot = {'one_shot_route': Mock(), 'arm_one_shot': Mock()}
            with (patch.dict(namespace, STATE=root / 'trial', UDISK=root, transaction=transaction,
                             inventory=Mock(return_value=(values, layout)), payloads=Mock(return_value=(candidates, {})),
                             idle=Mock(), wifi_profile=Mock(return_value={}), stock_command=Mock()),
                  patch.object(namespace['storage'], 'block_open', read),
                  patch.object(namespace['os'], 'sync')):
                stage(root, 'digest', boot, root / 'config', TEMPLATE, check=False, boot_staged=True)
            self.assertEqual([call.args for call in read.call_args_list], [('bootA',), ('rootfsA',)])
            transaction.write_payload.assert_not_called()
            self.assertEqual(boot['arm_one_shot'].call_args.args[:2], ('A', 'developer'))

    def test_boot_staged_rejects_changed_root_before_publishing_state(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
                stage = runpy.run_path(str(TOOLS / 'stage-once.py'))['stage']
            namespace = stage.__globals__
            root = Path(directory)
            boot_image = root / 'boot'
            rootfs = root / 'rootfs'
            boot_image.write_bytes(b'image')
            rootfs.write_bytes(b'after')
            digest = namespace['hashlib'].sha256(b'image').hexdigest()
            candidates = [('bootA', boot_image, 5, digest), ('rootfsA', rootfs, 5, digest)]
            devices = {name: payload for name, payload, _size, _digest in candidates}
            transaction = Mock()
            boot = {'one_shot_route': Mock(), 'arm_one_shot': Mock()}
            with (patch.dict(namespace, STATE=root / 'trial', UDISK=root, transaction=transaction,
                             inventory=Mock(return_value=({}, {'normal_slot': 'B'})),
                             payloads=Mock(return_value=(candidates, {})), idle=Mock(),
                             wifi_profile=Mock(return_value={'wpa_supplicant.conf': b'fixture'}),
                             stock_command=Mock()),
                  patch.object(namespace['storage'], 'block_open',
                               side_effect=lambda name: os.open(devices[name], os.O_RDONLY)),
                  patch.object(namespace['stock_wifi'], 'publish_staged_profile') as publish):
                with self.assertRaisesRegex(ValueError, 'reviewed snapshot'):
                    stage(root, 'digest', boot, root / 'config', TEMPLATE, check=False, boot_staged=True)
            self.assertFalse((root / 'trial').exists())
            self.assertEqual(transaction.mock_calls, [])
            publish.assert_not_called()
            boot['arm_one_shot'].assert_not_called()

    def test_squashfs_reuse_keeps_exact_kernel_verification(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            verify = runpy.run_path(str(TOOLS / 'stage-once.py'))['verify_staged_payloads']
        namespace = verify.__globals__
        manifest = {'layout': 'squashfs-overlay'}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            boot_path, root_path = root / 'boot', root / 'root'
            boot_path.write_bytes(b'kernel')
            root_path.write_bytes(b'changed')
            checksum = namespace['hashlib'].sha256(b'kernel').hexdigest()
            candidates = [('bootB', boot_path, 6, checksum), ('rootfsB', root_path, 7, 'old')]
            devices = {'bootB': boot_path, 'rootfsB': root_path}
            verify_overlay = Mock()
            with (patch.dict(namespace, inventory=Mock(return_value=({}, {})), verify_overlay=verify_overlay),
                  patch.object(namespace['storage'], 'block_open',
                               side_effect=lambda name: os.open(devices[name], os.O_RDONLY))):
                verify(Mock(), {}, root, {}, {}, candidates, 'B', manifest)
                self.assertEqual(verify_overlay.call_count, 1)
                boot_path.write_bytes(b'broken')
                verify_overlay.reset_mock()
                with self.assertRaisesRegex(ValueError, 'Existing inactive payload differs: bootB'):
                    verify(Mock(), {}, root, {}, {}, candidates, 'B', manifest)
                verify_overlay.assert_not_called()

    def test_missing_overlay_tools_preserves_only_exact_image_reuse(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            verify = runpy.run_path(str(TOOLS / 'stage-once.py'))['verify_overlay']
        namespace = verify.__globals__
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'image'
            root.write_bytes(b'image')
            checksum = namespace['hashlib'].sha256(b'image').hexdigest()
            with patch.object(namespace['slot_integrity'], 'tools_available', return_value=False):
                with root.open('rb') as payload:
                    verify(payload, root, 5, checksum, {})
                root.write_bytes(b'after')
                with root.open('rb') as payload:
                    with self.assertRaisesRegex(ValueError, 'requires debugfs and e2fsck'):
                        verify(payload, root, 5, checksum, {})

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
                                payloads=Mock(return_value=(candidates, {})), idle=Mock(),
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
                self.assertTrue(history.arm.call_args.kwargs['stock_run'])
                profile = namespace['stock_wifi'].staged_profile(root)
                self.assertEqual((profile / 'wpa_supplicant.conf').stat().st_mode & 0o777, 0o600)
                transaction.save.assert_called_once_with(
                    state, 'wifi-profile.json', namespace['stock_wifi'].fingerprints(
                        {'wpa_supplicant.conf': b'fixture'}))
