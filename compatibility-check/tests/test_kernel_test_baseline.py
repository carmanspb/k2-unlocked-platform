# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Baseline privacy, missing evidence and comparison semantics."""
import importlib.util
from pathlib import Path
import unittest
import struct
import tempfile

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('baseline_test', ROOT / 'shared/baseline.py')
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)


class StockFixture:
    def __init__(self):
        self.reads = []
        self.commands = []

    def read(self, path, limit=4096, binary=False):
        self.reads.append(path)
        values = {'/proc/device-tree/model': 'Fixture printer',
                  '/proc/device-tree/compatible': b'fixture,board\0',
                  '/proc/sys/kernel/osrelease': 'fixture-kernel',
                  '/proc/sys/kernel/random/boot_id': 'fixture-boot',
                  '/sys/devices/system/cpu/online': '0-1',
                  '/sys/devices/system/clocksource/clocksource0/current_clocksource': 'arch_sys_counter',
                  '/proc/cmdline': 'console=fixture root=/dev/mmcblk0p6 secret=must-not-be-retained'}
        return values[path]

    def command(self, args):
        self.commands.append(args)
        return '00000000000001' if args[-1] == 'sn' else 'fixture-value'

    def paths(self, pattern):
        return []

    def sha256(self, path):
        return 'a' * 64


class BaselineTests(unittest.TestCase):
    def test_base_trial_stock_minimum_in_packaged_runtime(self):
        from itertools import product
        from unittest.mock import Mock
        stock = Mock()
        panels = ('st7701_9bit_mipi_tjc_480_800', 'nv3049_mipi_tjc39_480_800')
        for structure, panel, version in product(
                ('0', '1'), panels, ('1.1.7.0', '1.1.7.1', '1.1.8.2', '1.1.8.3', '1.1.8.8', '1.1.8.9')):
            stock.command.side_effect = lambda args: {
                'board': 'board = CR0CN200400C10', 'struct_ver': 'struct_ver = ' + structure,
                'version': version,
            }[args[-1]]
            stock.read.side_effect = lambda path, **kw: (
                b'allwinner,t113_i\0arm,sun8iw20p1\0' if kw else 'lcm_id=' + panel)
            with self.subTest(structure=structure, panel=panel, version=version):
                if tuple(map(int, version.split('.'))) >= (1, 1, 8, 3):
                    baseline.base_trial_profile(stock)
                else:
                    with self.assertRaisesRegex(ValueError, 'requires Creality firmware version 1[.]1[.]8[.]3'):
                        baseline.base_trial_profile(stock)

    def test_layout_capture_skips_payload_reads_only_when_requested(self):
        from unittest.mock import patch
        stock = StockFixture()
        with patch.object(stock, 'sha256', wraps=stock.sha256) as digest:
            layout = baseline.capture(stock, hash_boot=False)
            digest.assert_not_called()
            full = baseline.capture(stock)
            self.assertEqual(digest.call_count, 2)
        self.assertNotIn('kernel_sha256', layout)
        for key in ('partitions', 'boot_settings', 'model', 'root', 'serial_number', 'errors'):
            self.assertEqual(layout[key], full[key])


    def regulatory(self, global_country='00', firmware='CN (CN/38)'):
        stock = StockFixture()
        original = stock.command
        def command(args):
            if args == ['iw', 'reg', 'get']:
                return 'global\ncountry ' + global_country + ': DFS-UNSET\nSSID=must-not-be-retained'
            if args == ['wl', '-i', 'wlan0', 'country']:
                if firmware is None:
                    raise FileNotFoundError()
                return firmware
            return original(args)
        stock.command = command
        return baseline.capture(stock, include_regulatory=True)

    def test_active_firmware_country_is_selected_without_user_confirmation(self):
        report = self.regulatory()
        self.assertEqual(report['wifi_regulatory']['selected'],
                         {'country': 'CN', 'ccode': 'CN', 'revision': 38, 'source': 'stock-wl-country'})
        self.assertEqual(report['wifi_regulatory']['kernel']['global_country'], '00')
        self.assertNotIn('must-not-be-retained', str(report))
        self.assertFalse(report['errors'])

    def test_firmware_country_name_suffix_is_discarded(self):
        report = self.regulatory(firmware='CN (CN/38) CHINA')
        self.assertEqual(report['wifi_regulatory']['selected']['country'], 'CN')
        self.assertEqual(report['wifi_regulatory']['selected']['revision'], 38)
        self.assertNotIn('CHINA', str(report))

    def test_conflicting_concrete_countries_are_not_selected(self):
        report = self.regulatory(global_country='US')
        self.assertEqual(report['wifi_regulatory']['status'], 'conflicting')
        self.assertIsNone(report['wifi_regulatory']['selected'])

    def test_global_country_is_used_when_firmware_getter_is_unavailable(self):
        selected = self.regulatory(global_country='DE', firmware=None)['wifi_regulatory']['selected']
        self.assertEqual(selected['country'], 'DE')
        self.assertEqual(selected['source'], 'stock-iw-global')

    def test_world_only_snapshot_does_not_guess_a_country(self):
        report = self.regulatory(firmware=None)
        self.assertEqual(report['wifi_regulatory']['status'], 'unavailable')
        self.assertIsNone(report['wifi_regulatory']['selected'])
        self.assertFalse(report['errors'])

    def test_regulatory_observation_is_not_a_hardware_identity_invariant(self):
        before = self.regulatory()
        after = dict(before)
        after.pop('wifi_regulatory')
        self.assertEqual(baseline.compare(before, after)['status'], 'passed')

    def test_partition_baseline_records_starts_and_labels_without_raw_uevent(self):
        stock = StockFixture()
        read = stock.read
        values = {'partition': '7', 'start': '700000', 'size': '614400', 'ro': '0',
                  'dev': '179:7', 'uevent': 'PARTNAME=rootfsB\nPARTUUID=must-not-be-retained\n'}
        stock.paths = lambda pattern: [Path('/sys/class/block/mmcblk0p7')] if pattern == '/sys/class/block/mmcblk0p*' else []
        stock.read = lambda path, *args, **kwargs: values[Path(path).name] if path.startswith('/sys/class/block/') else read(path, *args, **kwargs)
        result = baseline.capture(stock)
        self.assertFalse(result['errors'])
        self.assertEqual(result['schema'], 2)
        self.assertEqual(result['partitions']['mmcblk0p7'], dict(
            (key, value) for key, value in dict(values, label='rootfsB').items() if key != 'uevent'))
        self.assertNotIn('must-not-be-retained', str(result))
        values['uevent'] += 'PARTNAME=bootA\n'
        self.assertIn('partitions.mmcblk0p7.label', baseline.capture(stock)['errors'])

    def test_allowlist_does_not_retain_commandline_or_read_account_files(self):
        stock = StockFixture()
        report = baseline.capture(stock)
        self.assertEqual(report['errors'], [])
        self.assertEqual(report['root'], '/dev/mmcblk0p6')
        self.assertNotIn('must-not-be-retained', str(report))
        self.assertFalse(any('UDISK' in name or '/etc/' in name for name in stock.reads))
        self.assertEqual(stock.commands[0], ['/usr/bin/get_sn_mac.sh', 'sn'])
        self.assertNotIn(['/usr/bin/get_sn_mac.sh', 'mac'], stock.commands)

    def test_older_baseline_schema_cannot_verify_new_geometry_capture(self):
        current = baseline.capture(StockFixture())
        result = baseline.compare(dict(current, schema=1), current)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('baseline_schema', result['changed_fields'])

    def test_missing_stock_field_cannot_pass(self):
        report = baseline.capture(StockFixture())
        report['errors'].append('kernel_sha256.bootA')
        self.assertEqual(baseline.compare(report, report)['status'], 'inconclusive')

    def test_identity_or_slot_change_fails_but_boot_id_and_time_do_not(self):
        before = baseline.capture(StockFixture())
        after = dict(before, boot_id='another-boot', captured_at_utc='later')
        self.assertEqual(baseline.compare(before, after)['status'], 'passed')
        after['serial_number'] = '00000000000002'
        self.assertEqual(baseline.compare(before, after)['status'], 'failed')

    def test_missing_root_is_recorded_as_unavailable(self):
        stock = StockFixture()
        read = stock.read
        stock.read = lambda name, *args, **kwargs: 'no-root-here' if name == '/proc/cmdline' else read(name, *args, **kwargs)
        report = baseline.capture(stock)
        self.assertIn('root', report['errors'])
        self.assertIsNone(report['root'])


class StockTreeFingerprint(unittest.TestCase):
    def tree(self, value=3300000, padding=b'', duplicate=False, reverse=False):
        strings = b'compatible\0voltage\0'
        prop = lambda index, data: struct.pack('>3I',3,len(data),index)+data+bytes(-len(data)%4)
        properties = [prop(0,b'fixture,board\0'), prop(11,struct.pack('>I',value))]
        if reverse:
            properties.reverse()
        if duplicate:
            properties.append(properties[0])
        body=struct.pack('>I',1)+bytes(4)+b''.join(properties)+struct.pack('>2I',2,9)
        start=56; names=start+len(body); size=names+len(strings)+len(padding)
        return struct.pack('>10I',0xd00dfeed,size,start,names,40,17,16,0,len(strings),len(body))+bytes(16)+body+strings+padding

    def test_unused_memory_and_property_order_do_not_change_fingerprint(self):
        expected = baseline.tree_fingerprint(self.tree())
        self.assertEqual(expected, baseline.tree_fingerprint(self.tree(padding=b'arbitrary-unused-memory')))
        self.assertEqual(expected, baseline.tree_fingerprint(self.tree(reverse=True)))

    def test_electrical_property_changes_are_not_ignored(self):
        self.assertNotEqual(baseline.tree_fingerprint(self.tree()),
                            baseline.tree_fingerprint(self.tree(value=5000000)))

    def test_memory_reservations_and_boot_cpu_are_not_ignored(self):
        original = self.tree()
        h = list(struct.unpack_from('>10I', original))
        h[1] += 16; h[2] += 16; h[3] += 16
        reserved = struct.pack('>10I', *h) + struct.pack('>QQ', 0x48000000, 0x100000) + original[40:]
        expected = baseline.tree_fingerprint(original)
        self.assertNotEqual(expected, baseline.tree_fingerprint(reserved))
        changed_cpu = bytearray(original)
        struct.pack_into('>I', changed_cpu, 28, 1)
        self.assertNotEqual(expected, baseline.tree_fingerprint(changed_cpu))

    def test_duplicate_or_truncated_properties_are_rejected(self):
        for blob in (self.tree(duplicate=True), self.tree()[:-1], b'not a device tree'):
            with self.assertRaises(ValueError):
                baseline.tree_fingerprint(blob)


class SupportSnapshot(unittest.TestCase):
    def test_partial_inventory_does_not_publish_raw_errors(self):
        stock = StockFixture()
        snapshot = baseline.support_snapshot(stock)
        self.assertEqual(snapshot['Root slot'], 'A')
        self.assertEqual(snapshot['model'], 'unknown')
        report = baseline.support_report(snapshot, 'Installation stopped', ValueError('panel private-path'))
        self.assertIn('Check: panel', report)
        for secret in ('must-not-be-retained', 'private-path', 'fixture-value'):
            self.assertNotIn(secret, report)
        self.assertNotIn('sn', [command[-1] for command in stock.commands])

    def test_optional_reads_are_bounded_and_private(self):
        stock = StockFixture()
        def read(path, *args, **kwargs):
            if path.endswith('compatible'):
                return b'creality,k2plus\0allwinner,t113_i\0'
            if path.endswith('manfid'):
                return '0x000015'
            if path.endswith('size'):
                return '1234\nprivate'
            raise PermissionError('private')
        stock.read = read
        fields = baseline.hardware_details(stock)
        self.assertEqual(fields['Device tree compatible'], 'creality,k2plus, allwinner,t113_i')
        self.assertEqual(fields['eMMC manufacturer'], '0x000015')
        self.assertEqual(fields['eMMC sectors'], 'unknown')
        self.assertEqual(fields['Running kernel'], 'unknown')
        stock.command = lambda args: 123
        self.assertEqual(baseline.support_snapshot(stock), {'Hardware information': 'unavailable'})

    def storage_fixture(self):
        stock = StockFixture()
        values = {'/sys/block/mmcblk0/size': '61071360',
                  '/sys/block/mmcblk0/queue/logical_block_size': '4096'}
        for number, label, start, sectors in ((14, 'UDISK', '1500000', '50000000'),
                                               (2, 'env', '1280', '256'),
                                               (10, 'rootfs_data', '1200000', '250000')):
            root = f'/sys/class/block/mmcblk0p{number}'
            for field, value in dict(partition=str(number), start=start, size=sectors, ro='0',
                                     dev=f'179:{number}',
                                     uevent=f'PARTNAME={label}\nPARTUUID=secret-{number}').items():
                values[root + '/' + field] = value
        original = stock.read
        stock.read = lambda path, *args, **kwargs: values[path] if path in values else original(path, *args, **kwargs)
        stock.paths = lambda pattern: [Path('/sys/class/block/mmcblk0p' + n) for n in ('10', '14', '2')] if 'mmcblk0p' in pattern else []
        return stock, values

    def test_storage_geometry_is_read_only_and_sector_units_are_explicit(self):
        stock, values = self.storage_fixture()
        snapshot = baseline.support_snapshot(stock)
        report = baseline.support_report(snapshot, 'Hardware report only')
        self.assertIn('eMMC sectors: 61071360', report)
        self.assertIn('eMMC sector unit: 512 bytes (Linux sysfs)', report)
        self.assertIn('eMMC logical block size (bytes): 4096', report)
        self.assertIn('eMMC partition geometry (512-byte sectors): complete', report)
        self.assertIn('eMMC partition p14: number 14, label UDISK, start 1500000, sectors 50000000', report)
        self.assertLess(report.index('eMMC partition p2:'), report.index('eMMC partition p10:'))
        self.assertNotIn('secret-', str(snapshot))
        self.assertFalse(any(path.startswith('/dev/') or path.endswith(('/cid', '/serial')) for path in stock.reads))
        # The standalone launcher must execute the exact same collector.
        import runpy
        launcher = runpy.run_path(str(ROOT / 'compatibility-check/installer/install.py'))
        self.assertEqual(launcher['storage_geometry'](stock), baseline.storage_geometry(stock))
        self.assertEqual(launcher['support_report'](snapshot, 'Hardware report only'), report)

    def test_storage_geometry_reports_missing_fields_without_private_data(self):
        stock, values = self.storage_fixture()
        original = stock.read
        stock.read = lambda path, *args, **kwargs: (_ for _ in ()).throw(OSError('secret/path')) if path.endswith('/mmcblk0p14/start') else original(path, *args, **kwargs)
        values['/sys/class/block/mmcblk0p2/uevent'] = 'PARTNAME=private/path\nPARTUUID=secret'
        values['/sys/class/block/mmcblk0p10/size'] = 'bad-sector-count'
        geometry = baseline.storage_geometry(stock)
        self.assertEqual(geometry[baseline.PARTITION_REPORT_STATUS], 'partial')
        self.assertIn('start unknown', geometry['eMMC partition p14'])
        self.assertIn('label unknown', geometry['eMMC partition p2'])
        self.assertIn('sectors unknown', geometry['eMMC partition p10'])
        self.assertNotIn('secret', str(geometry))
        self.assertNotIn('private/path', str(geometry))
        stock.paths = lambda pattern: []
        self.assertEqual(baseline.storage_geometry(stock), {baseline.PARTITION_REPORT_STATUS: 'unknown'})

    def test_persisted_partition_rows_are_validated_on_replay(self):
        snapshot = {baseline.PARTITION_REPORT_STATUS: 'complete',
                    'eMMC partition p2': 'number 2, label env, start 1280, sectors 256',
                    'eMMC partition p3': 'number 3, label private/path, start 1536, sectors 256',
                    'eMMC partition p4': 'number 4, label 0123456789abcdef0123456789abcdef, start 1, sectors 2',
                    'eMMC logical block size (bytes)': '/private/path'}
        storage = baseline.assessment_fields(snapshot)['Storage']
        self.assertEqual(storage, {baseline.PARTITION_REPORT_STATUS: 'partial',
                                  'eMMC partition p2': snapshot['eMMC partition p2']})
        self.assertNotIn('private/path', '\n'.join(baseline.inventory_lines(snapshot)))

    def test_camera_route_omits_private_paths(self):
        with tempfile.TemporaryDirectory() as root:
            node = Path(root) / 'private/4101000.usb/usb1/1-1.2/1-1.2:1.0'
            node.mkdir(parents=True)
            stock = StockFixture()
            stock.read = lambda *args: '480'
            self.assertEqual(baseline.bus_location(node, 'usb', stock), ' at 4101000.usb/1.2 480 Mbps')

    def test_pro_without_broadcom_tools(self):
        stock = StockFixture()
        stock.command = lambda args: {'model': 'model = F012', 'board': '[sst] board = CR0CN200400C10',
                                      'struct_ver': 'struct_ver = 0', 'version': '1.1.8.3'}[args[-1]]
        stock.paths = lambda pattern: [Path('/missing/private')] if '/sdio/' in pattern else []
        stock.read = lambda path, *args: ('sdio:c07vC8A1d0082' if path.endswith('modalias') else
                                          'lcm_id=nv3049_mipi_tjc39_480_800 root=/dev/mmcblk0p7')
        report = baseline.support_report(baseline.support_snapshot(stock), 'Compatibility check stopped')
        for item in ('F012', 'CR0CN200400C10', '1.1.8.3', 'nv3049_mipi_tjc39_480_800', 'sdio:c07vC8A1d0082'):
            self.assertIn(item, report)
        self.assertNotIn('private', report.split('--- End hardware report')[0])
        invitation = report.split('--- End hardware report ---')[1]
        self.assertIn('Please submit a compatibility report on GitHub', invitation)
        self.assertIn('issues/new?template=printer_compatibility.yml', invitation)


    def test_wireless_status_never_exposes_peer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'device').mkdir()
            (root / 'aicwf_sdio').mkdir()
            (root / 'device/driver').symlink_to(root / 'aicwf_sdio')
            stock = StockFixture()
            stock.read = lambda *args: 'sdio:c07vC8A1d0082'
            stock.command = lambda args: 'Connected to 00:11:22:33:44:55 (on wlan0)\nSSID: private'
            self.assertEqual(baseline.wireless_status(stock, root), 'aicwf_sdio bound, associated')
            stock.command = lambda args: 'Not connected.'
            self.assertEqual(baseline.wireless_status(stock, root), 'aicwf_sdio bound, disconnected')
            stock.read = lambda *args: 'sdio:c00v02D0dA9BF'
            self.assertEqual(baseline.wireless_status(stock, root), 'unexpected driver binding')
            (root / 'device/driver').unlink()
            (root / 'brcmfmac').mkdir()
            (root / 'device/driver').symlink_to(root / 'brcmfmac')
            stock.read = lambda *args: 'sdio:c00v02D0dA9A6'
            stock.paths = lambda path: [root / 'device']
            self.assertEqual(baseline.wireless_status(stock, root), 'brcmfmac bound, disconnected')
            self.assertIn('AP6212A candidate', baseline.support_devices(stock, 'sdio'))


class UnifiedInventory(unittest.TestCase):
    def test_models_share_inventory_even_when_optional_reads_fail(self):
        from unittest.mock import Mock
        for model in ('F008', 'F012', 'F021'):
            with self.subTest(model=model):
                stock = Mock()
                stock.command.side_effect = ['model = ' + model, 'board = CR0123456', 'struct_ver = 0', '1.1.8.2']
                stock.paths.side_effect = OSError('private')
                stock.reported_versions.return_value = {'mcu': 'v1.2', 'mcu nozzle_mcu': 'v1.3'}
                stock.read.side_effect = lambda path, *args, **kwargs: {
                    '/tmp/.485_mcu_version': '{"Motors":[{"addr":"85","version":"mot2_002_081","uuid":"private"}],"CFSs":[]}',
                    '/tmp/.mcu_version': '{}',
                    '/tmp/.cam_version': '{"main_cam":{"manufactory":"STD-9613V2","cur_version":"20240727V003"}}',
                }[path] if path.startswith('/tmp/.') else ''
                snapshot = baseline.support_snapshot(stock)
                self.assertEqual(snapshot['model'], model)
                self.assertEqual(snapshot['Main MCU (Klipper)'], 'v1.2')
                self.assertEqual(snapshot['Nozzle MCU (Klipper)'], 'v1.3')
                self.assertIn('addr 85', snapshot['Motors (stock cache)'])
                self.assertEqual(snapshot['CFSs (stock cache)'], 'no entries')
                self.assertNotIn('private', str(snapshot))

    def test_stock_bus_names_and_camera_formats(self):
        from unittest.mock import Mock, patch
        stock = Mock()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            usb = root / '4101000.ehci0-controller/usb3/3-1/3-1:1.0'
            usb.mkdir(parents=True)
            i2c = root / '3-0014'
            i2c.mkdir()
            (i2c / 'driver').symlink_to(root / 'gt9xxnew_ts')
            (root / 'gt9xxnew_ts').mkdir()
            stock.read.side_effect = ['usb:v1D6Cp0103d0200', '480', 'of:NctpTctpCallwinner,goodix', 'goodix']
            stock.paths.return_value = [usb]
            self.assertIn('4101000.ehci0-controller/1 480 Mbps', baseline.support_devices(stock, 'usb'))
            stock.paths.return_value = [i2c]
            self.assertIn('goodix (gt9xxnew_ts) at 3-0014', baseline.support_devices(stock, 'i2c'))
        stock.command.return_value = "[0]: 'MJPG'\n[1]: 'H264'"
        with patch.object(Path, 'resolve', return_value=Path('/dev/video0')):
            details = baseline.camera_details(stock, {'video_node': '/dev/v4l/by-id/main-video0'})
        self.assertIn('MJPG/H264', details)
        baseline.camera_details(stock, {'video_node': '/private'})
        stock.command.assert_called_once_with(['/usr/bin/v4l2-ctl', '-d', '/dev/video0', '--list-formats'])


class LiveHardwareReport(unittest.TestCase):
    def test_motor_matching_requires_unique_valid_prefix(self):
        ids = {'x': list(range(8)), 'e': [], 'z': [0] * 8}
        record = {'uuid': '00 01 02 03 04 05 06 07 08 09 0a 0b', 'addr': '87'}
        self.assertEqual(baseline.motor_addresses(ids, {'Motors': [record]}), {'X': '87'})
        self.assertEqual(baseline.motor_addresses(ids, {'Motors': [record, record]}), {})
        self.assertEqual(baseline.motor_addresses(ids, {'Motors': []}), {})

    def test_saved_belt_reply_must_match_axis(self):
        command = {'type': 'command', 'message': 'BELT_MDL_INFO MDL_NAME=mdlx'}
        def reply(text):
            return {'type': 'response', 'message': '// ' + text}
        data = [command, reply(r"halversion:b'\x01\x02'"), reply(r"softversion:b'\x03\x04'")]
        self.assertEqual(baseline.belt_history(data + [reply('MDL_NAME: mdly')]), {})
        self.assertEqual(baseline.belt_history(data + [command, reply('MDL_NAME: mdlx')]), {})
        self.assertEqual(baseline.belt_history(data + [reply('MDL_NAME: mdlx')]),
                         {'Belt X (last diagnostic)': 'hardware bytes 01 02, firmware bytes 03 04'})

    def test_power_unknown_on_different_stock_script(self):
        stock = StockFixture()
        stock.read = lambda *args, **kwargs: b"unrecognized"
        self.assertEqual(baseline.nozzle_camera_power(stock), {})

    def test_live_status_completes_empty_stock_scan(self):
        from unittest.mock import Mock, patch
        stock = Mock(spec=baseline.Stock)
        stock.moonraker_port = 7126
        stock.reported_versions.return_value = {}
        stock.paths.return_value = []
        stock.command.return_value = ''
        stock.read.side_effect = lambda path, *args: {
            '/tmp/.485_mcu_version': '{"CFSs":[],"RFIDs":[{"addr":11,"version":"rfd0_000_010"}]}',
            '/sys/class/net/wlan0/operstate': 'up',
            '/sys/class/graphics/fb0/modes': 'U:480x800p-58',
        }.get(path, '')
        status = {'box': {'T1': {'state': 'connect', 'version': '1.5.3', 'sn': 'private'},
                          'T2': {'state': None, 'version': -1}},
                  'motor_control': {'motor_ready': True, 'dev_uuid': {'x': ['private'], 'e': []}},
                  'belt_mdl mdlx': {'tension': 0}}
        config = {'configfile': {'config': {'heater_bed': {'heater_pin': 'PC8', 'sensor_pin': 'PC4'},
                                           'extruder': {'step_pin': 'nozzle_mcu:PB5', 'dir_pin': '!nozzle_mcu:PB4',
                                                        'enable_pin': '!nozzle_mcu:PB2'},
                                           'private': 'private'}}}
        with patch.object(baseline, 'local_status', side_effect=[status, config]) as query:
            data = baseline.support_snapshot(stock)
        self.assertEqual([c.args[0] for c in query.call_args_list], [7126, 7126])
        self.assertEqual(data['CFS T1 (Klipper)'], 'connected, firmware 1.5.3')
        self.assertNotIn('CFSs (stock cache)', data)
        self.assertIn('no connection', data['CFS T2 (Klipper)'])
        self.assertIn('addr 11', data['RFIDs (stock cache)'])
        self.assertIn('main MCU', data['Bed control (configuration)'])
        self.assertNotIn('Bed MCU', data)
        self.assertIn('nozzle_mcu:PB5', data['Extruder (configuration)'])
        self.assertEqual(data['Motor IDs reported (Klipper)'], 'X')
        self.assertEqual(data['Extruder motor ID (Klipper)'], 'not reported')
        self.assertIn('unconfirmed', data['Belt X (Klipper)'])
        self.assertEqual(data['wlan0 link'], 'up')
        self.assertEqual(data['Framebuffer mode'], 'U:480x800p-58')
        self.assertNotIn('private', str(data))

    def test_partial_and_untrusted_data(self):
        fields = baseline.controller_details({'box': {'T1': [], 'T3': {'state': 'connect', 'version': 'private'},
                                                     'T4': {'state': 'connect', 'version': '1.2.2'}},
                                             'motor_control': None}, {})
        self.assertNotIn('private', str(fields))
        self.assertIn('T4', baseline.cfs_warning(fields))
        self.assertFalse(baseline.configured_routing({'heater_bed': {'heater_pin': 'bed:PC8', 'sensor_pin': 'PC4'}}))

    def test_bounded_loopback_only(self):
        from unittest.mock import patch
        with patch('http.client.HTTPConnection') as client:
            self.assertEqual(baseline.local_status(9999, 'box'), {})
            client.assert_not_called()
            response = client.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b' ' * 8193
            self.assertEqual(baseline.local_status(7125, 'box'), {})
            response.read.side_effect = TimeoutError('private')
            self.assertIn('Live peripherals', baseline.live_details(7125))
            client.assert_called_with('127.0.0.1', 7125, timeout=2)

    def test_video_nodes_grouped_by_port_and_discovery_timeout_redacted(self):
        from unittest.mock import Mock, patch
        stock = Mock()
        stock.paths.return_value = [Path('video0'), Path('video1'), Path('private')]
        stock.read.return_value = 'private send ADDR_BELT\nsend msg timeout\nsend ADDR_CFS\nreceived reply\nsend msg timeout'
        self.assertEqual(baseline.scan_timeouts(stock), {'BELT discovery (startup)': 'timeout recorded'})
        with patch.object(baseline, 'bus_location', return_value=' at 4101000.ehci0-controller/1 480 Mbps'):
            self.assertEqual(list(baseline.video_details(stock).values()), ['video0, video1'])
