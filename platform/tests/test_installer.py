# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise developer staging decisions without opening printer devices."""
import os
import argparse
import io
import json
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from itertools import product
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / 'platform/slot-trial'
BOOT = runpy.run_path(str(ROOT / 'platform/update/boot-selection'))
TEMPLATE = (ROOT / 'compatibility-check/runtime/stock-boot-template').read_text().strip()


class Installer(unittest.TestCase):
    def test_read_only_hardware_mode_never_installs(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            main = runpy.run_path(str(TOOLS / 'k2-install.py'))['main']
        ns = main.__globals__
        with (patch.object(sys, 'argv', ['k2-install.py', '--hardware-report']),
              patch.object(ns['baseline'], 'running_report', return_value='inventory'),
              patch.dict(ns, execute=Mock(side_effect=AssertionError('install'))),
              redirect_stdout(io.StringIO()) as output):
            main()
        self.assertEqual(output.getvalue().strip(), 'inventory')

    def test_optional_inventory_failure_does_not_block_installation_checks(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            main = runpy.run_path(str(TOOLS / 'k2-install.py'))['main']
        ns = main.__globals__
        execute = Mock()
        with (patch.object(sys, 'argv', ['k2-install.py', '--boot-once']),
              patch.object(ns['os'], 'geteuid', return_value=0),
              patch.object(ns['baseline'], '_support_snapshot', side_effect=RuntimeError('private')),
              patch.dict(ns, execute=execute)):
            main()
        execute.assert_called_once()
        self.assertTrue(execute.call_args.args[0].boot_once)

    def test_installer_reports_snapshot_before_failure(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            main = runpy.run_path(str(TOOLS / 'k2-install.py'))['main']
        ns = main.__globals__
        events = []
        output = io.StringIO()
        with (patch.object(sys, 'argv', ['k2-install.py']), patch.object(ns['os'], 'geteuid', return_value=0),
              patch.object(ns['baseline'], 'support_snapshot',
                           side_effect=lambda stock: events.append('inventory') or {'model': 'F012'}),
              patch.dict(ns, execute=Mock(side_effect=ValueError('Unsupported SDIO radio'))),
              patch('sys.stderr', io.StringIO()) as errors, redirect_stdout(output), self.assertRaises(SystemExit)):
            main()
        self.assertEqual(events, ['inventory'])
        self.assertIn('model: F012', output.getvalue())
        self.assertIn('Unsupported SDIO radio', errors.getvalue())

    def test_missing_radio_command_names_the_tool(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            command = runpy.run_path(str(TOOLS / 'k2-install.py'))['stock_command']
        with patch('shutil.which', return_value=None), self.assertRaisesRegex(ValueError, 'wl.*Broadcom'):
            command(['wl', 'country'])


    def test_developer_boot_stages_connection_settings_even_with_installed_radio(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            prepare = runpy.run_path(str(TOOLS / 'k2-install.py'))['prepare_radio_inputs']
        namespace = prepare.__globals__
        wifi = namespace['stock_wifi']
        with tempfile.TemporaryDirectory() as directory:
            udisk = Path(directory)
            radio = wifi.staged_radio(udisk).with_name('radio')
            radio.mkdir(parents=True)
            original = radio / 'country'
            original.write_bytes(b'US\n')
            settings = {'interfaces': b'auto wlan0\n', 'wpa_supplicant.conf': b'private-fixture'}
            with (patch.dict(namespace, UDISK=udisk, wifi_radio=Mock(return_value={'country': b'US\n'})),
                  patch.object(wifi, 'connection_profile', return_value=settings) as connection):
                target, seeds = prepare(Mock(), {'profile': 'minimal-linux'})
            self.assertEqual(target, wifi.staged_profile(udisk))
            self.assertEqual(seeds, dict(country=b'US\n', **settings))
            connection.assert_called_once_with(b'US', required=False)
            self.assertEqual(original.read_bytes(), b'US\n')

    def test_developer_ethernet_only_install_does_not_stage_wifi(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            prepare = runpy.run_path(str(TOOLS / 'k2-install.py'))['prepare_radio_inputs']
        namespace = prepare.__globals__
        wifi = namespace['stock_wifi']
        for radio in ({}, {'country': b'US\n'}):
            with self.subTest(radio_present=bool(radio)), tempfile.TemporaryDirectory() as directory:
                udisk = Path(directory)
                with (patch.dict(namespace, UDISK=udisk, wifi_radio=Mock(return_value=radio)),
                      patch.object(wifi, 'connection_profile', return_value={}) as connection):
                    target, seeds = prepare(Mock(), {'profile': 'minimal-linux'})
                self.assertEqual(target, wifi.staged_profile(udisk))
                self.assertEqual(seeds, {})
                if radio:
                    connection.assert_called_once_with(b'US', required=False)
                else:
                    connection.assert_not_called()
                self.assertFalse(target.exists())

    def test_developer_boot_uses_active_profile_from_stock_or_unlocked(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            prepare = runpy.run_path(str(TOOLS / 'k2-install.py'))['prepare_radio_inputs']
        namespace = prepare.__globals__
        wifi = namespace['stock_wifi']
        for runtime_present, stock_present in ((False, True), (True, False), (True, True)):
            with self.subTest(runtime=runtime_present, stock=stock_present), tempfile.TemporaryDirectory() as directory:
                runtime, stock = Mock(spec=Path), Mock(spec=Path)
                for config, present, key in ((runtime, runtime_present, b'a'), (stock, stock_present, b'b')):
                    data = b'network={\nssid="Fixture"\npsk=' + key * 64 + b'\n}\n'
                    config.is_file.return_value = present
                    config.stat.return_value = Mock(st_mode=0o100600, st_uid=0, st_size=len(data))
                    config.read_bytes.return_value = data
                    if not present:
                        config.stat.side_effect = FileNotFoundError('Fixture profile is absent')
                associated = Mock(stdout=b'Connected to 02:00:00:00:00:01\n    SSID: Fixture\n')
                with (patch.dict(namespace, UDISK=Path(directory),
                                 wifi_radio=Mock(return_value={'country': b'US\n'})),
                      patch.object(wifi, 'RUNTIME_CONFIG', runtime),
                      patch.object(wifi, 'STOCK_CONFIG', stock),
                      patch.object(wifi.subprocess, 'run', return_value=associated)):
                    target, seeds = prepare(Mock(), {'profile': 'minimal-linux'})
                self.assertEqual(target, wifi.staged_profile(Path(directory)))
                self.assertIn(b'psk=' + (b'a' if runtime_present else b'b') * 64,
                              seeds['wpa_supplicant.conf'])
                selected, unused = (runtime, stock) if runtime_present else (stock, runtime)
                selected.read_bytes.assert_called_once_with()
                unused.read_bytes.assert_not_called()

    def test_missing_active_wifi_profile_reports_unavailable_settings(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            wifi = runpy.run_path(str(TOOLS / 'k2-install.py'))['stock_wifi']
        missing = Mock(spec=Path)
        missing.is_file.return_value = False
        associated = Mock(stdout=b'Connected to 02:00:00:00:00:01\n    SSID: Fixture\n')
        with (patch.object(wifi, 'RUNTIME_CONFIG', missing),
              patch.object(wifi, 'STOCK_CONFIG', missing),
              patch.object(wifi.subprocess, 'run', return_value=associated)):
            with self.assertRaisesRegex(ValueError, 'Active Wi-Fi settings are unavailable'):
                wifi.connection_profile(b'US')
        missing.stat.assert_not_called()

    def test_optional_disconnected_wifi_does_not_read_credentials(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            wifi = runpy.run_path(str(TOOLS / 'k2-install.py'))['stock_wifi']
        config = Mock()
        with (patch.object(wifi, 'STOCK_CONFIG', config),
              patch.object(wifi.subprocess, 'run', return_value=Mock(stdout=b'Not connected.\n'))):
            self.assertEqual(wifi.connection_profile(b'US', required=False), {})
            config.stat.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'not associated'):
                wifi.connection_profile(b'US')

    def test_developer_profile_is_journaled_before_publication_and_cleaned(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            stage = runpy.run_path(str(TOOLS / 'k2-install.py'))['stage_radio_inputs']
        namespace = stage.__globals__
        wifi, transaction = namespace['stock_wifi'], namespace['transaction']
        for once in (True, False):
            with self.subTest(once=once), tempfile.TemporaryDirectory() as directory:
                udisk = Path(directory)
                state = udisk / 'trial'
                seeds = {'country': b'US\n', 'wpa_supplicant.conf': b'private-fixture'}
                publish = wifi.publish_wifi_bundle
                def checked_publish(root, target, data):
                    self.assertEqual(transaction.load(state, 'wifi-profile.json'), wifi.fingerprints(data))
                    publish(root, target, data)
                with (patch.dict(namespace, UDISK=udisk, STATE=state),
                      patch.object(wifi, 'publish_wifi_bundle', side_effect=checked_publish)):
                    stage(wifi.staged_profile(udisk), seeds, once=once)
                self.assertEqual(state.stat().st_mode & 0o777, 0o700)
                cleanup = namespace['cleanup']
                with (patch.dict(namespace, UDISK=udisk, STATE=state,
                                 inventory=Mock(return_value=({}, {})))):
                    cleanup({}, None, None)
                self.assertFalse(wifi.staged_profile(udisk).exists())
                self.assertFalse(state.exists())

    def test_developer_install_refuses_an_untracked_staged_profile(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            prepare = runpy.run_path(str(TOOLS / 'k2-install.py'))['prepare_radio_inputs']
        namespace = prepare.__globals__
        wifi = namespace['stock_wifi']
        with tempfile.TemporaryDirectory() as directory:
            udisk = Path(directory)
            old = {'country': b'US\n', 'wpa_supplicant.conf': b'old-fixture'}
            wifi.publish_staged_profile(udisk, old)
            with patch.dict(namespace, UDISK=udisk, wifi_radio=Mock()):
                with self.assertRaisesRegex(ValueError, 'earlier Developer Boot Wi-Fi profile'):
                    prepare(Mock(), {'profile': 'minimal-linux'})
                namespace['wifi_radio'].assert_not_called()
            self.assertEqual((wifi.staged_profile(udisk) / 'wpa_supplicant.conf').read_bytes(), old['wpa_supplicant.conf'])

    def test_normal_firmware_reuses_installed_radio_without_copying_connections(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            prepare = runpy.run_path(str(TOOLS / 'k2-install.py'))['prepare_radio_inputs']
        namespace = prepare.__globals__
        wifi = namespace['stock_wifi']
        with tempfile.TemporaryDirectory() as directory:
            udisk = Path(directory)
            wifi.staged_radio(udisk).with_name('radio').mkdir(parents=True)
            loader = Mock(side_effect=AssertionError('Unexpected stock credential read'))
            with (patch.dict(namespace, UDISK=udisk, wifi_radio=loader),
                  patch.object(wifi, 'connection_profile', side_effect=AssertionError('Unexpected connection copy'))):
                target, seeds = prepare(Mock(), {})
            self.assertEqual(target, wifi.staged_radio(udisk))
            self.assertEqual(seeds, {})
            loader.assert_not_called()

    def test_aic_radio_stages_only_matching_firmware(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            loader = runpy.run_path(str(TOOLS / 'k2-install.py'))['aic_radio_files']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for device, folder in [('C08D', 'aic8800dc'), ('0082', 'aic8800D80')]:
                path = root / folder
                path.mkdir()
                chip = folder[3:].lower()
                names = [f'aic_userconfig_{chip}.txt', f'fw_adid_{chip}_u02.bin',
                         f'fw_patch_{chip}_u02.bin', f'fw_patch_table_{chip}_u02.bin']
                names += (['fmacfw_8800d80_u02.bin'] if device == '0082' else
                          ['fmacfw_patch_8800dc_u02.bin', 'fmacfw_patch_tbl_8800dc_u02.bin',
                           'fmacfw_calib_8800dc_u02.bin'])
                for name in names + ['extra.txt', 'aic_userconfig_other.txt']:
                    (path / name).write_bytes(b'fixture')
                with patch.dict(loader.__globals__, read_private=lambda file, limit: file.read_bytes()):
                    self.assertEqual(set(loader(device, root)), {'aic-device', *names})
                    (path / names[0]).unlink()
                    with self.assertRaisesRegex(ValueError, 'Incomplete AIC'):
                        loader(device, root)

    def test_pro_aic_without_broadcom_wl(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            radio = runpy.run_path(str(TOOLS / 'k2-install.py'))['wifi_radio']
        ns = radio.__globals__
        for device in ('C08D', '0082'):
            stock = Mock()
            stock.read.side_effect = ['02:00:00:00:00:01', 'sdio:c07vC8A1d' + device]
            with (patch.object(Path, 'exists', return_value=True),
                  patch.object(ns['stock_wifi'], 'active_config', return_value=None),
                  patch.object(ns['shutil'], 'which', side_effect=lambda name, **kw: '/usr/sbin/iw' if name == 'iw' else None),
                  patch.object(ns['subprocess'], 'run', return_value=Mock(stdout=b'country US: DFS-FCC')),
                  patch.dict(ns, stock_command=Mock(side_effect=AssertionError('wl')),
                             aic_radio_files=lambda chip: {'aic-device': chip.encode()})):
                self.assertEqual(radio(stock)['aic-device'], device.encode())

    def test_stock_wifi_stages_radio_without_an_active_connection(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            wifi_radio = runpy.run_path(str(TOOLS / 'k2-install.py'))['wifi_radio']
        namespace = wifi_radio.__globals__
        firmware = Path('/lib/firmware/fw_bcm43456c5_ag.bin')
        calibration = Path('/lib/firmware/nvram_ap6256.txt')
        inputs = {namespace['stock_wifi'].STOCK_CONFIG: b'country=US\n',
                  firmware: b'firmware', calibration: b'# AP6256_NVRAM\nmacaddr=old\nboardrev=1\n'}
        stock = Mock()
        stock.read.side_effect = ['02:00:00:00:00:01', 'sdio:c00v02D0dA9BF', '']
        with (patch.object(Path, 'exists', return_value=True),
              patch.object(Path, 'is_file', autospec=True, side_effect=inputs.__contains__),
              patch.object(namespace['shutil'], 'which', return_value='/usr/sbin/iw'),
              patch.object(namespace['subprocess'], 'run', side_effect=AssertionError('SSID query')),
              patch.dict(namespace, read_private=lambda path, limit: inputs[path],
                         stock_command=Mock(return_value='US (US/34) fixture\n'))):
            seeds = wifi_radio(stock)
        self.assertEqual(seeds['brcmfmac43456-sdio.bin'], b'firmware')
        self.assertEqual(seeds['country'], b'US\n')
        self.assertIn(b'country\0', seeds['radio-country.get'])
        self.assertIn(b'US\0\0', seeds['radio-country.expected'])
        self.assertNotIn('interfaces', seeds)
        self.assertNotIn('wpa_supplicant.conf', seeds)
        self.assertIn(b'boardrev=1\nmacaddr=02:00:00:00:00:01\nccode=US\nregrev=34\n',
                      seeds['brcmfmac43456-sdio.txt'])

    def test_ap6212a_selects_only_matching_stock_files(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            radio = runpy.run_path(str(TOOLS / 'k2-install.py'))['wifi_radio']
        ns = radio.__globals__
        folder = Path('/lib/firmware')
        inputs = {folder / 'fw_bcm43438a1.bin': b'43430a1',
                  folder / 'nvram_ap6212a.txt': b'#AP6212A_NVRAM_V1\nccode=CN\nboardrev=1\n',
                  folder / 'fw_bcm43456c5_ag.bin': b'other',
                  folder / 'nvram_ap6256.txt': b'#AP6256_NVRAM'}
        def collect():
            stock = Mock()
            stock.read.side_effect = ['02:00:00:00:00:01', 'sdio:c00v02D0dA9A6', '']
            return radio(stock)
        with (patch.object(Path, 'exists', return_value=True),
              patch.object(Path, 'is_file', autospec=True, side_effect=inputs.__contains__),
              patch.object(ns['stock_wifi'], 'active_config', return_value=None),
              patch.object(ns['shutil'], 'which', return_value='/usr/sbin/iw'),
              patch.object(ns['subprocess'], 'run', return_value=Mock(stdout=b'country US: DFS-FCC')),
              patch.dict(ns, read_private=lambda path, limit: inputs[path],
                         stock_command=Mock(return_value='US (US/34) fixture\n'))):
            seeds = collect()
            self.assertNotIn('brcmfmac43456-sdio.bin', seeds)
            self.assertEqual(seeds['brcmfmac43430-sdio.bin'], b'43430a1')
            self.assertEqual(seeds['brcmfmac43430-sdio.txt'],
                             b'#AP6212A_NVRAM_V1\nboardrev=1\nmacaddr=02:00:00:00:00:01\nccode=US\nregrev=34\n')
            inputs[folder / 'nvram_ap6212a.txt'] = b'#AP6256_NVRAM'
            with self.assertRaisesRegex(ValueError, 'AP6212A'):
                collect()
            del inputs[folder / 'nvram_ap6212a.txt']
            with self.assertRaisesRegex(ValueError, 'Cannot locate'):
                collect()

    def test_cleanup_preserves_a_modified_staged_profile(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            stage = runpy.run_path(str(TOOLS / 'k2-install.py'))['install']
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

    def test_hardware_only_staging_has_private_wifi_permissions(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            install = runpy.run_path(str(TOOLS / 'k2-install.py'))['install']
        wifi = install.__globals__['stock_wifi']
        with tempfile.TemporaryDirectory() as directory:
            udisk = Path(directory)
            staged = wifi.staged_radio(udisk)
            previous_umask = os.umask(0o077)
            try:
                wifi.publish_wifi_bundle(udisk, staged, {'country': b'US\n'})
            finally:
                os.umask(previous_umask)
            self.assertEqual(staged, udisk / '.k2-unlocked/system/platform/wifi/radio.staged')
            self.assertEqual((udisk / '.k2-unlocked').stat().st_mode & 0o777, 0o711)
            self.assertEqual(staged.stat().st_mode & 0o777, 0o700)
            self.assertEqual(staged.parent.stat().st_mode & 0o777, 0o700)
            self.assertEqual((staged / 'country').stat().st_mode & 0o777, 0o600)

    def test_alpine_wifi_reads_broadcom_country_without_stock_wl(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            wifi_radio = runpy.run_path(str(TOOLS / 'k2-install.py'))['wifi_radio']
        namespace = wifi_radio.__globals__
        stock_wifi = namespace['stock_wifi']
        country_files = stock_wifi.radio_country_files(b'US', b'US', 34)
        firmware = Path('/lib/firmware/brcm')
        inputs = {Path('/run/k2-unlocked/wpa_supplicant.conf'): b'country=US\n',
                  **{firmware / name: b'firmware' for name in namespace['RADIO_FILES']}}
        stock = Mock()
        stock.read.side_effect = ['02:00:00:00:00:01', 'sdio:c00v02D0dA9BF', '']

        def run(args, **_kwargs):
            self.assertEqual(args[3:7], ['vendor', 'recvbin', '0x001018', '0x1'])
            self.assertEqual(Path(args[-1]).read_bytes(), country_files['radio-country.get'])
            return Mock(stdout=country_files['radio-country.expected'])

        with (patch.object(Path, 'exists', return_value=True),
              patch.object(Path, 'is_file', autospec=True, side_effect=inputs.__contains__),
              patch.object(namespace['shutil'], 'which',
                           side_effect=lambda name, **_: '/usr/sbin/iw' if name == 'iw' else None),
              patch.object(namespace['subprocess'], 'run', side_effect=run),
              patch.dict(namespace, read_private=lambda path, limit: inputs[path],
                         stock_command=Mock(side_effect=AssertionError('stock-only command')))):
            seeds = wifi_radio(stock)
        self.assertEqual(seeds['radio-country.expected'], country_files['radio-country.expected'])
        self.assertEqual(seeds['brcmfmac43456-sdio.bin'], b'firmware')

    def test_developer_boot_route_uses_ext4_and_preserves_the_default(self):
        for origin, target, root in (('A', 'B', 7), ('B', 'A', 6)):
            with self.subTest(origin=origin):
                stock = dict(bootcmd=BOOT['BOOT_COMMAND'], boot_normal=BOOT['NORMAL_ROUTE'],
                             boot_partition='boot' + origin, root_partition='rootfs' + origin,
                             boot_fastboot=BOOT['STOCK_FASTBOOT'], setargs_nand=TEMPLATE, setargs_mmc=BOOT['MMC_BOOT_TEMPLATE'])
                route = BOOT['one_shot_route'](stock, target, 'developer', TEMPLATE, stock_run=True)
                self.assertIn('boot' + target, route['k2_compat_load'])
                self.assertIn(f'mmc_root /dev/mmcblk0p{root}', route['k2_compat_load'])
                self.assertIn('run setargs_mmc', route['k2_compat_load'])
                self.assertEqual(route['boot_fastboot'], 'run k2_compat_load k2_compat_boot boot_normal')
                self.assertEqual(route['k2_compat_boot'],
                                 f'setenv bootargs ${{bootargs}} k2_dev_origin={origin}')
                self.assertNotIn('&&', ' '.join(route.values()))
                self.assertIn(f'k2_dev_origin={origin}', route['k2_compat_boot'])
                self.assertEqual(BOOT['selected'](dict(stock, **route)), origin)
                with self.assertRaisesRegex(ValueError, 'inactive slot'):
                    BOOT['one_shot_route'](stock, origin, 'developer', TEMPLATE)

    def test_udisk_is_verified_with_the_running_kernels_device_number(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            verify = runpy.run_path(str(TOOLS / 'k2-install.py'))['verify_udisk']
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
        values = {'start': '2300000', 'size': '58000000', 'uevent': 'PARTNAME=UDISK', 'dev': '179:14'}
        stock = Mock(read=Mock(side_effect=lambda path: values[Path(path).name]))
        mount = Mock()
        mount.is_symlink.return_value = False
        mount.is_mount.return_value = True
        mount.stat.return_value.st_dev = os.makedev(179, 14)
        with patch.dict(verify.__globals__, UDISK=mount):
            with self.assertRaisesRegex(ValueError, 'geometry differs'):
                verify(stock, values, 'k2-plus')
            verify(stock, values, 'k2-pro')

    def test_install_and_boot_once_write_inactive_pair_before_selection(self):
        for (running, inactive), once, model, profile in product((('A', 'B'), ('B', 'A')),
                                                       (True, False), ('k2-plus', 'k2-pro'), ('firmware', 'minimal-linux')):
            with self.subTest(running=running, once=once, model=model), tempfile.TemporaryDirectory() as directory:
                with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
                    install = runpy.run_path(str(TOOLS / 'k2-install.py'))['install']
                namespace = install.__globals__
                root = Path(directory)
                values, layout = {}, {'normal_slot': running, 'running_slot': running, 'model': model}
                candidates = [('boot' + inactive, root / 'boot', 1, 'digest'),
                              ('rootfs' + inactive, root / 'root', 1, 'digest')]
                history = Mock()
                boot = {'one_shot_route': Mock(), 'arm_one_shot': history.arm, 'promote': history.promote,
                        'RTC_FLAG': Mock(read_text=Mock(return_value='0x0'))}
                with (patch.dict(namespace, STATE=root / 'trial', UDISK=root,
                                 ready=Mock(return_value=(values, layout)), inventory=Mock(return_value=(values, layout)),
                                 payloads=Mock(return_value=(candidates, {'profile': profile})), wifi_radio=Mock(return_value={}),
                                 transaction=Mock(write_payload=history.write), stock_command=history.reboot,
                                 deploy_slot_switcher=history.deploy, installation_files=Mock(prepare=Mock(return_value=(None, None)))),
                      patch.object(namespace['os'], 'sync')):
                    with redirect_stdout(io.StringIO()) as output:
                        install(root, None, boot, root / 'config', TEMPLATE, once=once)
                    namespace['payloads'].assert_called_once_with(root, None, running, model)
                self.assertIn('Installation completed successfully.', output.getvalue())
                if once:
                    self.assertIn(f'Rebooting into slot {inactive} for a one-time trial.', output.getvalue())
                    self.assertIn(f'Slot {running} remains the default boot slot.', output.getvalue())
                else:
                    self.assertIn(f'Slot {inactive} is now the default boot slot.', output.getvalue())
                    self.assertIn('Rebooting into K2 Unlocked.', output.getvalue())
                self.assertEqual([call[0] for call in history.mock_calls], ['write', 'write'] + (['deploy'] if profile == 'minimal-linux' else []) +
                                 ['arm' if once else 'promote', 'reboot'])
                self.assertEqual([call.args[:2] for call in history.write.call_args_list],
                                 [('boot' + inactive, running), ('rootfs' + inactive, running)])
                self.assertEqual(boot['one_shot_route'].call_args.args[1], inactive)
                self.assertEqual((history.arm if once else history.promote).call_args.args[0], inactive)
                if not once:
                    self.assertEqual(history.promote.call_args.kwargs['runtime'], root)

    def test_switch_targets_explicit_slot_or_opposite_of_configured_default(self):
        switch = runpy.run_path(str(TOOLS / 'k2-switch.py'))['switch']
        for default, running, requested in product(('A', 'B'), ('A', 'B'), ('A', 'B', 'opposite')):
            with self.subTest(default=default, running=running, requested=requested):
                layout = {'normal_slot': default, 'running_slot': running}
                inventory = Mock(return_value=({}, layout))
                ready = Mock(return_value=({}, layout))
                boot = {'promote': Mock()}
                command = Mock()
                tools = {'baseline': Mock(), 'inventory': inventory, 'ready': ready,
                         'require': BOOT['require'], 'stock_command': command}
                with (patch.dict(switch.__globals__, installed_system=Mock(return_value='K2 Unlocked')),
                      patch('builtins.print') as screen):
                    switch(boot, '/fixture/fw_env.config', TEMPLATE, requested, tools)
                target = {'A': 'B', 'B': 'A'}[default] if requested == 'opposite' else requested
                self.assertIn(f'slot {target} (K2 Unlocked)', screen.call_args.args[0])
                if target == default:
                    boot['promote'].assert_not_called()
                    ready.assert_not_called()
                else:
                    boot['promote'].assert_called_once_with(
                        target, command=command, config='/fixture/fw_env.config', runtime=Path('/fixture'))
                command.assert_not_called()


    def test_reboot_choice_rechecks_idle_before_rebooting(self):
        offer = runpy.run_path(str(TOOLS / 'k2-switch.py'))['offer_reboot']
        history = Mock()
        tools = {'idle': history.idle, 'stock_command': history.command}
        with (patch('builtins.input', side_effect=['', 'invalid', '1']),
              patch('builtins.print'), patch.object(Path, 'is_file', return_value=False)):
            offer(tools)
        self.assertEqual([call[0] for call in history.mock_calls], ['idle', 'command'])
        history.command.assert_called_once_with(['reboot'])
        history.reset_mock()
        history.idle.side_effect = ValueError('Printer is busy')
        with (patch('builtins.input', return_value='1'), patch('builtins.print'),
              patch.object(Path, 'is_file', return_value=False), self.assertRaisesRegex(ValueError, 'busy')):
            offer(tools)
        history.command.assert_not_called()

    def test_reboot_later_and_termination_do_not_reboot(self):
        offer = runpy.run_path(str(TOOLS / 'k2-switch.py'))['offer_reboot']
        tools = {'idle': Mock(), 'stock_command': Mock()}
        for answer in ('2', EOFError(), KeyboardInterrupt()):
            with (patch('builtins.input', side_effect=[answer]), patch('builtins.print')):
                offer(tools)
        tools['idle'].assert_not_called()
        tools['stock_command'].assert_not_called()

    def test_switcher_offers_reboot_only_after_successful_interactive_selection(self):
        main = runpy.run_path(str(TOOLS / 'k2-switch.py'))['main']
        tools = {'boot_session': lambda: nullcontext(({}, 'config', TEMPLATE))}
        for interactive, target in ((True, 'B'), (True, ''), (False, 'B')):
            switch, offer = Mock(), Mock()
            argv = ['k2-switch.py'] if interactive else ['k2-switch.py', '--slot', 'B']
            with (patch.object(sys, 'argv', argv), patch.object(sys.stdin, 'isatty', return_value=interactive),
                  patch.dict(main.__globals__, installer_tools=lambda: tools, switch=switch, offer_reboot=offer,
                             choose_slot=lambda *_: (target, 'snapshot'))):
                main()
                self.assertEqual(offer.call_count, int(interactive and bool(target)))
                if target:
                    switch.side_effect = ValueError('Selection failed')
                    with self.assertRaises(SystemExit):
                        main()
                    self.assertEqual(offer.call_count, int(interactive and bool(target)))

    def test_interactive_switch_lists_two_k2_versions_and_cancels(self):
        choose = runpy.run_path(str(TOOLS / 'k2-switch.py'))['choose_slot']
        layout = {'running_slot': 'B', 'normal_slot': 'A'}
        tools = {'baseline': Mock(), 'inventory': Mock(return_value=({}, layout))}
        for answer, target in (('b', 'B'), ('', '')):
            with (patch.dict(choose.__globals__, installed_system=Mock(
                      side_effect=['K2 Unlocked 0.1.0-alpha.1', 'K2 Unlocked 0.1.0-beta.2'])),
                  patch('builtins.input', return_value=answer) as prompt,
                  patch('builtins.print') as screen):
                self.assertEqual(choose({}, 'config', tools), (target, ({}, layout)))
            self.assertIn('K2 Unlocked 0.1.0-alpha.1', screen.call_args_list[0].args[0])
            self.assertTrue(screen.call_args_list[0].args[0].endswith('Default'))
            self.assertIn('K2 Unlocked 0.1.0-beta.2', screen.call_args_list[1].args[0])
            self.assertTrue(screen.call_args_list[1].args[0].endswith('Running'))
            self.assertIn('Enter to cancel', prompt.call_args.args[0])

    def test_one_time_menu_requires_creality_default_and_identified_k2(self):
        choose = runpy.run_path(str(TOOLS / 'k2-switch.py'))['choose_slot']
        for inactive, expected in (('K2 Unlocked', 'once'), ('Unknown', None)):
            layout = {'running_slot': 'A', 'normal_slot': 'A'}
            snapshot = ({}, layout)
            tools = {'baseline': Mock(), 'inventory': Mock(return_value=snapshot)}
            with (patch.dict(choose.__globals__, installed_system=Mock(
                      side_effect=['Creality stock', inactive])),
                  patch('builtins.input', return_value='1'), patch('builtins.print')):
                if expected:
                    self.assertEqual(choose({}, 'config', tools), (expected, snapshot))
                else:
                    with self.assertRaises(ValueError):
                        choose({}, 'config', tools)

    def test_one_time_boot_checks_readiness_and_never_promotes(self):
        once = runpy.run_path(str(TOOLS / 'k2-switch.py'))['boot_unlocked_once']
        snapshot = ({'boot_fastboot': 'fastboot'}, {'running_slot': 'A', 'normal_slot': 'A'})
        with tempfile.TemporaryDirectory() as directory:
            for answer, busy in (('n', False), ('y', True), ('y', False)):
                history = Mock()
                history.idle.side_effect = ValueError('Printer is busy') if busy else None
                boot = {'one_shot_route': Mock(), 'promote': Mock()}
                history.ready.return_value = snapshot
                tools = {
                    'baseline': Mock(), 'inventory': Mock(return_value=snapshot),
                    'installation_files': Mock(update_guard=lambda _: nullcontext()),
                    'UDISK': Path(directory), 'STATE': Path(directory) / 'trial',
                    'require': BOOT['require'], 'verify_install_origin': Mock(),
                    'idle': history.idle, 'ready': history.ready, 'create_trial_state': history.stage,
                    'arm_boot_once': history.arm, 'stock_command': history.command,
                }
                outcome = self.assertRaisesRegex(ValueError, 'busy') if busy else nullcontext()
                with (patch.dict(once.__globals__, installed_system=Mock(
                          side_effect=['Creality stock', 'K2 Unlocked 0.1.0'])),
                      patch('builtins.input', return_value=answer) as prompt, patch('builtins.print') as screen,
                      patch.object(os, 'sync'), outcome):
                    once(boot, 'config', TEMPLATE, tools, expected=snapshot)
                expected = [] if answer == 'n' else ['idle'] if busy else ['idle', 'ready', 'stage', 'arm', 'command']
                self.assertEqual([call[0] for call in history.mock_calls], expected)
                self.assertIn('K2 Unlocked once from slot B', prompt.call_args.args[0])
                self.assertIn('slot A (Creality stock)', prompt.call_args.args[0])
                if expected[-1:] == ['command']:
                    self.assertIn('K2 Unlocked once from slot B', screen.call_args.args[0])
                    self.assertIn('slot A (Creality stock)', screen.call_args.args[0])
                    history.arm.assert_called_once_with(boot, 'config', TEMPLATE, 'B', snapshot[0])
                    history.command.assert_called_once_with(['reboot'])
                boot['promote'].assert_not_called()

    def test_slot_identity_uses_local_os_release_build_record(self):
        identify = runpy.run_path(str(TOOLS / 'k2-switch.py'))['root_identity']
        tools = {'read_private': lambda path, limit: path.read_bytes()}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            release = root / 'usr/lib/os-release'
            release.parent.mkdir(parents=True)
            release.write_text('K2_PLATFORM_VERSION="0.1.0"\n')
            self.assertEqual(identify(root, tools), 'Unknown')
            with release.open('a') as stream:
                stream.write(f'BUILD_ID="{"a" * 40}"\n')
            self.assertEqual(identify(root, tools), 'K2 Unlocked 0.1.0')

    def test_legacy_overlay_identity_when_stock_cannot_mount_squashfs(self):
        identify = runpy.run_path(str(TOOLS / 'k2-switch.py'))['root_identity']
        tools = {'read_private': lambda path, limit: path.read_bytes(), 'stock_command': Mock()}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / '.k2-slot'
            root.mkdir()
            (root / 'base.squashfs').write_bytes(b'hsqs')
            (root / 'writable.ext4').write_bytes(bytes(1080) + b'\x53\xef')
            init = root / 'sbin/init'
            init.parent.mkdir()
            with patch.dict(identify.__globals__, mounted_root=lambda *_: nullcontext(None)):
                init.write_bytes(b'\x7fELF')
                self.assertEqual(identify(root, tools, inspect_base=True), 'Unknown')
                init.write_bytes(b'\x7fELF/base.squashfs\0/writable.ext4\0/.k2-slot/dev\0'
                                 b'lowerdir=/lower,upperdir=/writable/upper,workdir=/writable/work\0')
                self.assertEqual(identify(root, tools, inspect_base=True), 'K2 Unlocked')
                installed = identify.__globals__['installed_system']
                with patch.dict(installed.__globals__, Path=lambda _: root.parent):
                    self.assertEqual(installed('B', 'B', None, tools), 'Unknown')
                    with patch.object(Path, 'is_mount', return_value=True):
                        self.assertEqual(installed('B', 'B', None, tools), 'K2 Unlocked')
                (root / 'writable.ext4').write_bytes(bytes(1082))
                self.assertEqual(identify(root, tools, inspect_base=True), 'Unknown')

    def test_slot_identity_requires_local_evidence(self):
        identify = runpy.run_path(str(TOOLS / 'k2-switch.py'))['root_identity']
        tools = {'read_private': lambda path, limit: path.read_bytes()}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / 'etc/k2-unlocked/build.json'
            marker.parent.mkdir(parents=True)
            marker.write_text('{"platform_version": "0.1.0-beta.2", "source_revision": "' + 'a' * 40 + '"}')
            self.assertEqual(identify(root, tools), 'K2 Unlocked 0.1.0-beta.2')
            packaged = root / 'k2-build.json'
            marker.rename(packaged)
            self.assertEqual(identify(root, tools, inspect_base=True), 'K2 Unlocked 0.1.0-beta.2')
            marker.symlink_to(packaged)
            packaged.write_text('{"platform_version": "0.1.0-beta.2"}')
            self.assertEqual(identify(root, tools), 'Unknown')
            stock = root / 'usr/bin'
            stock.mkdir(parents=True)
            (stock / 'keybox').touch()
            self.assertEqual(identify(root, tools), 'Unknown')
            (stock / 'get_sn_mac.sh').touch()
            self.assertEqual(identify(root, tools), 'Creality stock')

    def test_inactive_slot_recognizes_stock_squashfs_and_ext4(self):
        identify = runpy.run_path(str(TOOLS / 'k2-switch.py'))['inactive_identity']
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / 'rootfs'
            for magic, filesystem, options, identity in (
                    (b'hsqs', 'squashfs', 'ro,nodev,nosuid,noexec', 'Creality stock'),
                    (b'\0' * 4, 'ext4', 'ro,noload,nodev,nosuid,noexec', 'K2 Unlocked 0.1.0')):
                image.write_bytes(magic)
                mount = Mock(return_value=nullcontext(Path(directory)))
                read = Mock(return_value=identity)
                tools = {'stock_command': Mock()}
                with patch.dict(identify.__globals__, mounted_root=mount, root_identity=read):
                    self.assertEqual(identify(image, tools), identity)
                mount.assert_called_once_with(tools['stock_command'], image, filesystem, options)
                self.assertEqual(read.call_args.kwargs, {'inspect_base': filesystem == 'ext4'})

    def test_slot_mount_is_read_only_and_released_after_inspection(self):
        mount = runpy.run_path(str(TOOLS / 'k2-switch.py'))['mounted_root']
        command = Mock()
        with self.assertRaisesRegex(ValueError, 'test inspection'):
            with mount(command, '/dev/example', 'ext4', 'ro,noload,nodev,nosuid,noexec') as root:
                self.assertEqual(command.call_args.args[0],
                                 ['mount', '-t', 'ext4', '-o', 'ro,noload,nodev,nosuid,noexec',
                                  '/dev/example', str(root)])
                raise ValueError('test inspection')
        self.assertEqual(command.call_args.args[0], ['umount', str(root)])
        self.assertFalse(root.exists())

    def test_switch_refuses_a_changed_boot_state(self):
        switch = runpy.run_path(str(TOOLS / 'k2-switch.py'))['switch']
        layout = {'normal_slot': 'A', 'running_slot': 'A'}
        tools = {'baseline': Mock(), 'inventory': Mock(side_effect=[({}, layout), ({'changed': 'yes'}, layout)]),
                 'ready': Mock(return_value=({}, layout)), 'require': BOOT['require'], 'stock_command': Mock()}
        boot = {'promote': Mock()}
        with (patch.dict(switch.__globals__, installed_system=Mock(return_value='K2 Unlocked')),
              self.assertRaisesRegex(ValueError, 'Boot state changed')):
            switch(boot, 'config', TEMPLATE, 'B', tools)
        boot['promote'].assert_not_called()

    def test_deploys_and_replaces_the_switcher_on_shared_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
                deploy = runpy.run_path(str(TOOLS / 'k2-install.py'))['deploy_slot_switcher']
            udisk = Path(directory)
            target = udisk / '.k2-unlocked/tools/k2-switch.py'
            for source in ('# first switcher', '# replacement switcher'):
                with patch.dict(deploy.__globals__, UDISK=udisk, BUNDLED_SWITCH_SOURCE=source):
                    deploy()
                self.assertEqual(target.read_text(), source)
            target.unlink()
            target.symlink_to(udisk / 'untouched')
            with patch.dict(deploy.__globals__, UDISK=udisk, BUNDLED_SWITCH_SOURCE='# replacement'):
                with self.assertRaisesRegex(ValueError, 'Unsafe existing slot switcher'):
                    deploy()
            self.assertTrue(target.is_symlink())

    def test_filament_guard_requires_explicit_unloaded_sensor(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            guard = runpy.run_path(str(TOOLS / 'k2-install.py'))['require_unloaded_filament']
        for detected in (False, True, None, 0, 'false'):
            status = {'webhooks': {'state': 'ready'},
                      'filament_switch_sensor filament_sensor': {'filament_detected': detected}}
            response = Mock(read=Mock(return_value=json.dumps({'result': {'status': status}}).encode()))
            with (self.subTest(detected=detected),
                  patch('urllib.request.urlopen',
                               return_value=nullcontext(response)) as query):
                if detected is False:
                    guard()
                elif detected is True:
                    with self.assertRaisesRegex(ValueError, 'Please unload.*same installation command again'):
                        guard()
                else:
                    with self.assertRaisesRegex(ValueError, 'Cannot verify'):
                        guard()
            self.assertIn('filament_detected', query.call_args.args[0])
            self.assertEqual(query.call_args.kwargs['timeout'], 5)

    def test_openklipper_filament_check_preserves_the_gate_on_both_ports(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            guard = runpy.run_path(str(TOOLS / 'k2-install.py'))['require_unloaded_filament']
        for loaded in (True, False):
            status = {'webhooks': {'state': 'ready'},
                      'filament_switch_sensor filament_sensor': {'filament_detected': loaded}}
            response = io.BytesIO(json.dumps({'result': {'status': status}}).encode())
            with patch('urllib.request.urlopen', side_effect=[ConnectionRefusedError(), response]) as query:
                if loaded:
                    with self.assertRaisesRegex(ValueError, 'Filament is loaded'):
                        guard()
                else:
                    guard()
                self.assertEqual([c.args[0].split('/')[2] for c in query.call_args_list],
                                 ['127.0.0.1:7125', '127.0.0.1:7126'])
        with patch('urllib.request.urlopen', side_effect=ConnectionRefusedError()) as query:
            with self.assertRaisesRegex(ValueError, 'Cannot verify'):
                guard()
            self.assertEqual(query.call_count, 2)

    def test_filament_guard_stops_on_unavailable_or_invalid_status(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            guard = runpy.run_path(str(TOOLS / 'k2-install.py'))['require_unloaded_filament']
        for data in (b'{}', b'not json', b'null', b'x' * (128 * 1024 + 1),
                     json.dumps({'result': {'status': {'webhooks': {'state': 'shutdown'}}}}).encode()):
            with self.subTest(data=data[:40]):
                response = Mock(read=Mock(return_value=data))
                with patch('urllib.request.urlopen', return_value=nullcontext(response)):
                    with self.assertRaisesRegex(ValueError, 'Cannot verify.*same installation command again'):
                        guard()
        with patch('urllib.request.urlopen', side_effect=OSError('offline')):
            with self.assertRaisesRegex(ValueError, 'Cannot verify'):
                guard()

    def test_both_install_modes_stop_before_changes_when_filament_is_loaded(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            execute = runpy.run_path(str(TOOLS / 'k2-install.py'))['execute']
        for once, fail_at_start in product((True, False), (True, False)):
            with self.subTest(once=once, fail_at_start=fail_at_start):
                args = argparse.Namespace(clear_boot_once=False, boot_once=once, install=not once,
                                          image=Path('.'), sha256=None)
                session, installed = Mock(), Mock()
                error = ValueError('Filament is loaded. Please unload')
                eligibility = Mock(side_effect=error) if fail_at_start else Mock()
                with patch.dict(execute.__globals__, eligibility=eligibility,
                                require_unloaded_filament=Mock(side_effect=error),
                                warning=Mock(return_value=True), boot_session=session, install=installed):
                    with self.assertRaisesRegex(ValueError, 'Filament is loaded'):
                        execute(args)
                session.assert_not_called()
                installed.assert_not_called()

    def test_install_readiness_does_not_depend_on_stock_moonraker(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            ready = runpy.run_path(str(TOOLS / 'k2-install.py'))['ready']
        values = {'boot_fastboot': 'stock'}
        layout = {'normal_slot': 'A', 'running_slot': 'A'}
        stock, config = Mock(), Mock()
        boot = {'STOCK_FASTBOOT': 'stock', 'STOCK_RUN_KEYS': ()}
        idle = Mock(side_effect=AssertionError('Moonraker must not be queried'))
        with (patch.dict(ready.__globals__, inventory=Mock(return_value=(values, layout)), idle=idle),
              patch.object(ready.__globals__['os'].path, 'lexists', return_value=False)):
            self.assertEqual(ready(stock, boot, config, 'template'), (values, layout))
        idle.assert_not_called()

    def test_install_refuses_trial_running_without_promoting(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            install = runpy.run_path(str(TOOLS / 'k2-install.py'))['install']
        with patch.dict(install.__globals__, ready=Mock(return_value=({}, {'normal_slot': 'A', 'running_slot': 'B'}))):
            with self.assertRaisesRegex(ValueError, 'Return to the default slot'):
                install(Path('.'), None, {}, 'config', TEMPLATE, once=True)

    def test_installer_requires_stock_before_opening_boot_session(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            eligibility = runpy.run_path(str(TOOLS / 'k2-install.py'))['eligibility']
        namespace = eligibility.__globals__
        for has_platform, has_trial_marker in ((True, False), (False, True)):
            with self.subTest(platform=has_platform, trial=has_trial_marker):
                stock, session = Mock(), Mock()
                stock.read.return_value = 'root=/dev/mmcblk0p7' + (' k2_dev_origin=A' if has_trial_marker else '')
                with (patch.dict(namespace, boot_session=session,
                                 Path=Mock(return_value=Mock(**{'is_dir.return_value': has_platform}))),
                      patch.object(namespace['os'], 'geteuid', return_value=0),
                      patch.object(namespace['baseline'], 'Stock', return_value=stock)):
                    self.assertRaisesRegex(ValueError, 'Reboot into stock Creality firmware', eligibility)
                    session.assert_not_called()

    def test_installer_accepts_supported_stock_versions(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            eligibility = runpy.run_path(str(TOOLS / 'k2-install.py'))['eligibility']
        namespace = eligibility.__globals__
        stock = Mock(read=Mock(return_value='root=/dev/mmcblk0p7'))
        unloaded = Mock()
        for version in ('1.1.5.5', 'V1.1.6.1', '1.1.7.0', '1.1.8.0', 'V1.1.8.0', '1.1.9.0', '2.0.0'):
            unloaded.reset_mock()
            with self.subTest(version=version), patch.dict(namespace,
                    boot_session=lambda **_: nullcontext(('boot', 'config', TEMPLATE)),
                    inventory=Mock(return_value=({'version': version}, {'model': 'k2-plus', 'running_slot': 'A'})),
                    require_unloaded_filament=unloaded):
                with (patch.object(namespace['os'], 'geteuid', return_value=0),
                      patch.object(namespace['baseline'], 'Stock', return_value=stock)):
                    with redirect_stdout(io.StringIO()) as output:
                        self.assertEqual(eligibility(), 'k2-plus')
                    self.assertEqual(output.getvalue().splitlines()[:3], [
                        'Checking installation prerequisites...', '  ✓ Root access',
                        '  ✓ Running stock Creality firmware'])
                    self.assertIn(f'✓ Supported stock firmware version: {version}', output.getvalue())
                    self.assertIn('✓ Filament is unloaded', output.getvalue())
                    unloaded.assert_called_once_with()

    def test_installer_rejects_unknown_or_unsupported_stock_version(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            eligibility = runpy.run_path(str(TOOLS / 'k2-install.py'))['eligibility']
        namespace = eligibility.__globals__
        cases = [('k2-plus', v) for v in (None, '', 'unknown', '1.1.5.2', 'V1.1.5.4', '1.1.8.0-extra')]
        cases.extend([('k2-pro', '1.1.7.0'), ('k2-pro', 'V1.1.7.9')])
        for model, version in cases:
            with self.subTest(model=model, version=version), patch.dict(namespace,
                    boot_session=lambda **_: nullcontext(('boot', 'config', TEMPLATE)),
                    inventory=Mock(return_value=({'version': version}, {'model': model, 'running_slot': 'A'}))):
                with (patch.object(namespace['os'], 'geteuid', return_value=0),
                      patch.object(namespace['baseline'], 'Stock', return_value=Mock(read=Mock(return_value='root=/dev/mmcblk0p6')))):
                    reason = 'version'
                    if version in ('1.1.5.2', 'V1.1.5.4', '1.1.7.0', 'V1.1.7.9'):
                        reason = 'K2 Plus.*1.1.5.5' if model == 'k2-plus' else 'K2 Pro.*1.1.8.3'
                    with self.assertRaisesRegex(ValueError, reason):
                        eligibility()

    def test_model_detection_checks_factory_tree_and_panel(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            detect = runpy.run_path(str(TOOLS / 'k2-install.py'))['detect_model']
        panel = 'lcm_id=st7701_9bit_mipi_tjc_480_800'
        plus_panel = 'lcm_id=gc9503cv_ue_480_800'
        for variant in ('tjc', 'tjc_lc', 'tjc_lc6', 'dc'):
            stock = Mock(command=Mock(return_value='model = F008'), read=Mock(return_value=b'allwinner,t113_i'))
            self.assertEqual(detect(stock, [f'lcm_id=st7701_9bit_spi_{variant}_480_800']), 'k2-plus')
        nv = 'lcm_id=nv3049_mipi_tjc39_480_800'
        for factory, compatible, arguments, expected in (
                ('model = F012', b'allwinner,t113_i', [nv], 'k2-pro'),
                ('model = F008', b'creality,k2plus\0', [], 'k2-plus'),
                ('model = F008', b'allwinner,t113_i\0', [plus_panel], 'k2-plus'),
                ('model = F008', b'creality,k2plus\0', [plus_panel], 'k2-plus'),
                ('[sst] model = F012', b'creality,k2pro\0', [panel], 'k2-pro'),
                ('model = F012', b'allwinner,t113_i\0', [panel], 'k2-pro')):
            with self.subTest(factory=factory, compatible=compatible):
                stock = Mock(command=Mock(return_value=factory), read=Mock(return_value=compatible))
                self.assertEqual(detect(stock, arguments), expected)
        for factory, compatible, arguments in (
                ('model = F008', b'allwinner,t113_i', [nv]),
                ('model = F012', b'creality,k2plus\0', [panel]),
                ('model = F012', b'creality,k2pro\0', []),
                ('model = F008', b'creality,k2plus\0', [panel]),
                ('model = F012', b'creality,k2pro\0', [plus_panel]),
                ('model = F008', b'creality,k2plus\0', [plus_panel, plus_panel]),
                ('model = F008', b'creality,k2plus\0', ['lcm_id=unknown']),
                ('model = F021', b'allwinner,t113_i', [panel]),
                ('model = F021\nmodel = F012', b'allwinner,t113_i', [panel]),
                ('model = F013', b'creality,k2pro\0', [panel])):
            with self.subTest(rejected=factory, compatible=compatible, arguments=arguments):
                stock = Mock(command=Mock(return_value=factory), read=Mock(return_value=compatible))
                with self.assertRaises(ValueError):
                    detect(stock, arguments)

    def test_unlocked_model_detection_uses_qualified_device_tree(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            detect = runpy.run_path(str(TOOLS / 'k2-install.py'))['detect_model']
        panel = 'lcm_id=st7701_9bit_mipi_tjc_480_800'
        plus_panel = 'lcm_id=gc9503cv_ue_480_800'
        for tree, args, expected in (
                (b'creality,k2plus\0', ['k2_dev_origin=A'], 'k2-plus'),
                (b'creality,k2plus\0', ['k2_dev_origin=A', plus_panel], 'k2-plus'),
                (b'creality,k2pro\0', ['k2_dev_origin=B', panel], 'k2-pro')):
            stock = Mock(read=Mock(return_value=tree))
            self.assertEqual(detect(stock, args), expected)
            stock.command.assert_not_called()
        for tree, args in ((b'allwinner,t113_i\0', ['k2_dev_origin=A']),
                           (b'creality,k2plus\0creality,k2pro\0', ['k2_dev_origin=B']),
                           (b'creality,k2\0', ['k2_dev_origin=A', panel]),
                           (b'creality,k2\0creality,k2pro\0', ['k2_dev_origin=B', panel]),
                           (b'creality,k2plus\0', ['k2_dev_origin=A', panel]),
                           (b'creality,k2pro\0', ['k2_dev_origin=B', plus_panel])):
            stock = Mock(read=Mock(return_value=tree))
            with self.assertRaises(ValueError):
                detect(stock, args)
            stock.command.assert_not_called()

    def test_boot_session_validates_model_specific_udisk_before_lock(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            session = runpy.run_path(str(TOOLS / 'k2-install.py'))['boot_session']
        namespace = session.__wrapped__.__globals__
        storage = namespace['storage']
        partitions = {}
        for label, (minor, size) in storage.PAYLOADS.items():
            partitions[f'mmcblk0p{minor}'] = {'partition': str(minor), 'start': namespace['SLOT_OFFSETS'][label],
                                             'size': str(size // 512), 'dev': f'179:{minor}', 'label': label}
        udisk = {'partition': '14', 'start': '2300000', 'size': '58000000',
                 'dev': '179:14', 'label': 'UDISK', 'uevent': 'PARTNAME=UDISK'}
        partitions['mmcblk0p14'] = udisk
        stock = Mock()
        stock.read.side_effect = lambda path, **kwargs: {
            '/proc/cmdline': 'root=/dev/mmcblk0p7 lcm_id=st7701_9bit_mipi_tjc_480_800',
            '/proc/device-tree/compatible': b'creality,k2pro\0',
        }.get(path, udisk.get(Path(path).name))
        stock.command.return_value = 'model = F012'
        mount = Mock()
        mount.is_symlink.return_value = False
        mount.is_mount.return_value = True
        mount.stat.return_value.st_dev = os.makedev(179, 14)
        lock = Mock(return_value=nullcontext())
        with (patch.object(namespace['os'], 'geteuid', return_value=0),
              patch.object(namespace['baseline'], 'Stock', return_value=stock),
              patch.object(namespace['baseline'], 'partition_inventory', return_value=(partitions, [])),
              patch.dict(namespace, UDISK=mount, boot_tools=Mock(return_value=(
                  {'developer_lock': lock}, TEMPLATE)))):
            report = Mock()
            with session(report=report):
                pass
            self.assertEqual([call.args[0] for call in report.call_args_list],
                             ['Printer model: k2-pro', 'Partition layout and UDISK mount'])
            lock.assert_called_once()
            mount.stat.return_value.st_dev = os.makedev(179, 15)
            with self.assertRaisesRegex(ValueError, 'must be mounted'):
                with session():
                    self.fail('Invalid mount reached the session')
            lock.assert_called_once()

    def test_package_must_name_detected_model(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            payloads = runpy.run_path(str(TOOLS / 'k2-install.py'))['payloads']
        manifest = {'schema': 1, 'profile': 'firmware', 'models': ['k2-plus'],
                    'files': {'boot.img': 'a' * 64, 'rootfs.ext4': 'b' * 64}}
        with patch.dict(payloads.__globals__, read_private=Mock(return_value=json.dumps(manifest).encode())):
            with self.assertRaisesRegex(ValueError, 'does not support this printer'):
                payloads(Path('.'), None, 'A', 'k2-pro')

    def test_interactive_modes_and_acknowledgment_gate_install(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            execute = runpy.run_path(str(TOOLS / 'k2-install.py'))['execute']
        namespace = execute.__globals__
        for answer, accepted, expected in (('1', True, True), ('2', True, False), ('3', True, None),
                                            ('1', False, None)):
            with self.subTest(answer=answer, accepted=accepted):
                installed = Mock()
                args = argparse.Namespace(clear_boot_once=False, boot_once=False, install=False,
                                          image=Path('.'), sha256=None)
                with (patch.dict(namespace, eligibility=Mock(), warning=Mock(return_value=accepted),
                                 require_unloaded_filament=Mock(),
                                 boot_session=lambda: nullcontext(('boot', 'config', TEMPLATE)), install=installed,
                                 installation_files=Mock(locked=lambda _: nullcontext())),
                      patch('builtins.input', return_value=answer)):
                    execute(args)
                if expected is None:
                    installed.assert_not_called()
                else:
                    self.assertEqual(installed.call_args.kwargs['once'], expected)

    def test_warning_requires_exact_phrase(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            warning = runpy.run_path(str(TOOLS / 'k2-install.py'))['warning']
        phrase = warning.__globals__['ACKNOWLEDGMENT']
        for answer, accepted in ((phrase, True), (phrase.lower(), False), (phrase + ' ', False), ('', False)):
            with self.subTest(answer=answer), patch('builtins.input', return_value=answer):
                self.assertEqual(warning('k2-plus'), accepted)
        with patch('builtins.input', return_value=''), redirect_stdout(io.StringIO()) as output:
            warning('k2-pro')
        self.assertIn('if-the-original-firmware-still-will-not-start', output.getvalue())
        self.assertIn('Ensure the printer is idle and all heaters are turned off.', output.getvalue())
        self.assertIn('The installer does not verify this through Moonraker', output.getvalue())
        self.assertNotIn('/k2-plus/firmware-flashing', output.getvalue())

    def test_command_line_modes_share_acknowledgment_gate(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            execute = runpy.run_path(str(TOOLS / 'k2-install.py'))['execute']
        namespace = execute.__globals__
        for once, accepted in product((True, False), (True, False)):
            with self.subTest(once=once, accepted=accepted):
                args = argparse.Namespace(clear_boot_once=False, boot_once=once, install=not once,
                                          image=Path('.'), sha256=None)
                installed = Mock()
                output = io.StringIO()
                def session():
                    self.assertIn('Preparing the installation...', output.getvalue())
                    return nullcontext(('boot', 'config', TEMPLATE))
                with redirect_stdout(output), patch.dict(namespace, eligibility=Mock(), warning=Mock(return_value=accepted),
                                 require_unloaded_filament=Mock(),
                                menu=Mock(side_effect=AssertionError('unexpected menu')),
                                boot_session=session, install=installed,
                                installation_files=Mock(locked=lambda _: nullcontext())):
                    execute(args)
                self.assertEqual('Preparing the installation...' in output.getvalue(), accepted)
                self.assertEqual(installed.call_count, int(accepted))
                if accepted:
                    self.assertEqual(installed.call_args.kwargs['once'], once)

    def test_progress_reports_percent_and_human_readable_size(self):
        with patch.object(sys, 'path', [str(ROOT / 'shared'), *sys.path]):
            import pair_storage
        with patch.object(sys.stdout, 'isatty', return_value=False):
            messages = []
            meter = pair_storage.byte_progress('Readback', messages.append)
            meter(0, 1024 * 1024)
            meter(512 * 1024, 1024 * 1024)
            meter(1024 * 1024, 1024 * 1024)
        self.assertTrue(any('Readback: 50% (0.5/1.0 MiB)' in message for message in messages))
        self.assertTrue(any('Readback: 100% (1.0/1.0 MiB)' in message for message in messages))


    def test_clears_only_recognized_consumed_developer_handler(self):
        clear = BOOT['clear_developer_route']
        stock = dict(bootcmd=BOOT['BOOT_COMMAND'], boot_normal=BOOT['NORMAL_ROUTE'],
                     boot_partition='bootA', root_partition='rootfsA',
                     boot_fastboot=BOOT['STOCK_FASTBOOT'], setargs_nand=TEMPLATE, setargs_mmc=BOOT['MMC_BOOT_TEMPLATE'])
        route = BOOT['one_shot_route'](stock, 'B', 'developer', TEMPLATE, stock_run=True)
        values = dict(stock, **route)
        flag = Mock()
        flag.read_text.return_value = '0x0'
        commit = Mock()
        with patch.dict(clear.__globals__, environment=Mock(return_value=values), RTC_FLAG=flag, commit=commit):
            self.assertEqual(clear(values, TEMPLATE), stock)
            self.assertEqual(commit.call_args.args[:2], (values, {key: stock.get(key) for key in route}))
            commit.reset_mock()
            flag.read_text.return_value = '0x5f'
            with self.assertRaisesRegex(ValueError, 'still active'):
                clear(values, TEMPLATE)
            for other in (dict(values, k2_compat_boot='unrecognized'),
                          dict(stock, **BOOT['one_shot_route'](stock, 'B', 'compatibility-k2-plus',
                                                               TEMPLATE, stock_run=True))):
                with self.assertRaisesRegex(ValueError, 'Unrecognized temporary boot handler'):
                    clear(other, TEMPLATE)
            commit.assert_not_called()

    def test_clear_boot_once_checks_stock_then_only_restores_saved_intent(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            clear = runpy.run_path(str(TOOLS / 'k2-install.py'))['clear_boot_once']
        values = {'boot_fastboot': 'run k2_compat_load k2_compat_boot'}
        inventory = Mock(return_value=(values, {'normal_slot': 'B'}))
        idle, restore, command = Mock(side_effect=OSError('Moonraker unavailable')), Mock(), Mock()
        with patch.dict(clear.__globals__, inventory=inventory, idle=idle,
                        restore_boot_intent=restore, stock_command=command):
            clear(BOOT, 'fixture-config', TEMPLATE)
            self.assertTrue(inventory.call_args.kwargs['for_write'])
            idle.assert_not_called()
            restore.assert_called_once_with(BOOT, 'fixture-config', TEMPLATE, 'B')
            command.assert_not_called()
            restore.reset_mock()
            inventory.side_effect = ValueError('A one-time boot request is already active')
            with self.assertRaisesRegex(ValueError, 'already active'):
                clear(BOOT, 'fixture-config', TEMPLATE)
            restore.assert_not_called()

    def test_trial_install_requires_legacy_flag_before_writing(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            install = runpy.run_path(str(TOOLS / 'k2-install.py'))['install']
        values, layout = {}, {'normal_slot': 'A', 'running_slot': 'A', 'model': 'k2-plus'}
        boot = {'RTC_FLAG': Mock(read_text=Mock(side_effect=FileNotFoundError('legacy flag missing')))}
        write = Mock()
        with patch.dict(install.__globals__, ready=Mock(return_value=(values, layout)),
                        transaction=Mock(write_payload=write)), self.assertRaisesRegex(FileNotFoundError, 'legacy flag missing'):
            install(Path('.'), None, boot, 'config', TEMPLATE, once=True)
        write.assert_not_called()

    def test_failed_inactive_write_never_selects_or_reboots(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            install = runpy.run_path(str(TOOLS / 'k2-install.py'))['install']
        values, layout = {}, {'normal_slot': 'A', 'running_slot': 'A', 'model': 'k2-plus'}
        boot = {'one_shot_route': Mock(), 'arm_one_shot': Mock(), 'promote': Mock(),
                'RTC_FLAG': Mock(read_text=Mock(return_value='0x0'))}
        for once in (True, False):
            command = Mock()
            with patch.dict(install.__globals__, ready=Mock(return_value=(values, layout)),
                            inventory=Mock(return_value=(values, layout)),
                            payloads=Mock(return_value=([('bootB', Path('boot'), 1, 'digest')], {})),
                            wifi_radio=Mock(return_value={}), stock_command=command,
                            installation_files=Mock(prepare=Mock(return_value=(None, None))),
                            transaction=Mock(write_payload=Mock(side_effect=OSError('write failed')))):
                with self.assertRaisesRegex(OSError, 'write failed'):
                    install(Path('.'), None, boot, 'config', TEMPLATE, once=once)
            command.assert_not_called()
        boot['arm_one_shot'].assert_not_called()
        boot['promote'].assert_not_called()


    def test_inventory_distinguishes_running_trial_from_default(self):
        with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
            inventory = runpy.run_path(str(TOOLS / 'k2-install.py'))['inventory']
        namespace = inventory.__globals__
        storage = namespace['storage']
        partitions = {}
        for label, (minor, size) in storage.PAYLOADS.items():
            partitions[f'mmcblk0p{minor}'] = {'partition': str(minor), 'start': namespace['SLOT_OFFSETS'][label],
                                             'size': str(size // 512), 'dev': f'179:{minor}', 'label': label}
        partitions['mmcblk0p14'] = {'partition': '14', 'start': '2209792', 'size': '58861535',
                                     'dev': '179:14', 'label': 'UDISK'}
        values = {'boot_partition': 'bootA', 'root_partition': 'rootfsA'}
        stock = Mock()
        stock.read.side_effect = ['root=/dev/mmcblk0p7', b'creality,k2plus\0']
        stock.command.return_value = 'model = F008'
        flag = Mock(return_value='0x0')
        boot = {'verify_devices': Mock(), 'environment': Mock(return_value=values),
                'selected': Mock(return_value='A'), 'read_rtc_flag': flag}
        with (patch.object(namespace['baseline'], 'partition_inventory', return_value=(partitions, [])),
              patch.object(storage, 'block_usage', return_value=({'179:7', '179:6'}, set())),
              patch.dict(namespace, verify_udisk=Mock())):
            observed, layout = inventory(stock, boot, 'config')
        self.assertEqual(observed, values)
        self.assertEqual((layout['normal_slot'], layout['running_slot']), ('A', 'B'))
        flag.assert_called_once_with()
        boot['selected'].return_value = 'B'
        boot['environment'].return_value = {'boot_partition': 'bootB', 'root_partition': 'rootfsB'}
        stock.read.side_effect = ['root=/dev/mmcblk0p7 k2_dev_origin=A', b'creality,k2plus\0']
        with (patch.object(namespace['baseline'], 'partition_inventory', return_value=(partitions, [])),
              patch.object(storage, 'block_usage', return_value=({'179:7'}, set())),
              patch.dict(namespace, verify_udisk=Mock())):
            with self.assertRaisesRegex(ValueError, 'Reboot after switching'):
                inventory(stock, boot, 'config', for_write=True)


    def test_storage_roles_allow_normal_boot_without_protecting_inactive_slot(self):
        script = (TOOLS / 'trial-storage').read_text().split('select_roles "$(cat /proc/cmdline)"', 1)[0]
        command = script + '\nselect_roles "$1"; printf "%s:%s:%s" "$active" "$protected_boot" "$protected_root"'
        for args, expected in (
            ('root=/dev/mmcblk0p6', '6::'), ('root=/dev/mmcblk0p7', '7::'),
            ('root=/dev/mmcblk0p7 k2_dev_origin=A', '7:4:6'),
            ('root=/dev/mmcblk0p6 k2_dev_origin=B', '6:5:7'),
        ):
            result = subprocess.run(['sh', '-c', command, 'fixture', args], capture_output=True, text=True)
            self.assertEqual((result.returncode, result.stdout), (0, expected))
        for args in ('root=/dev/mmcblk0p6 k2_dev_origin=A',
                     'root=/dev/mmcblk0p7 k2_dev_origin=C', 'root=/dev/mmcblk0p8',
                     'root=/dev/mmcblk0p6 root=/dev/mmcblk0p7'):
            result = subprocess.run(['sh', '-c', command, 'fixture', args], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
