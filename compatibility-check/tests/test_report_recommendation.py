# SPDX-License-Identifier: GPL-3.0-only
"""Test actual report classification with sanitized physical-reference identities."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[2]
with mock.patch.object(sys, 'path', [str(ROOT / 'compatibility-check/runtime'), str(ROOT / 'shared'), *sys.path]):
    import report_recommendation as advice
    import shared_workflow as workflow
    import shared_transaction as transaction

REGISTRY = ROOT / 'compatibility-check/installer/confirmed-hardware.json'
KERNEL = '6.18.66-k2unlocked-2.0.1'
PARTITIONS = [
    [1, 'boot-resource', 73728, 16384], [2, 'env', 90112, 2048],
    [3, 'env-redund', 92160, 2048], [4, 'bootA', 94208, 32768],
    [5, 'bootB', 126976, 32768], [6, 'rootfsA', 159744, 614400],
    [7, 'rootfsB', 774144, 614400], [8, 'dsp0', 1388544, 2048],
    [9, 'private', 1390592, 32768], [10, 'rootfs_data', 1423360, 524288],
    [11, 'rvA', 1947648, 65536], [12, 'rvB', 2013184, 65536],
    [13, 'rv_data', 2078720, 131072], [14, 'UDISK', 2209792, 58861535],
]


def known_result():
    request = {'slot': 'B', 'mode': 'compatibility-k2-plus', 'kernel_release': KERNEL,
               'panel': 'gc9503cv_ue_480_800'}
    log = ('K2 compatibility check booted\nmodel=k2-plus\nroot=/dev/mmcblk0p7\n'
           f'kernel={KERNEL}\nk2-panel-enabled=gc9503cv_ue_480_800\n'
           'touchscreen=found\nphysical-touch-targets-result 5/5\nphysical-touch-targets-passed\n'
           'screen-readback-valid=1\nudisk=mounted-read-only\n'
           'wifi-radio=ap6256\nwifi-check=registered-down\n'
           'chamber-usb=1d6c:0103 rev=0200 mode=h264-1080p15\n'
           'uvc-capture-summary 30 frames 0 errors 2307 ms\nuvc-1080p-repeated-capture-passed\n'
           '--- settled devices ---\n'
           'device=/sys/devices/mmc1:0001:1 driver=brcmfmac modalias=sdio:c00v02D0dA9BF\n'
           'device=/sys/devices/mmc1:0001:2 driver=brcmfmac modalias=sdio:c00v02D0dA9BF\n'
           'device=/sys/devices/mmc1:0001:3 driver=unbound modalias=sdio:c02v02D0dA9BF\n'
           'device=/sys/devices/0-0014 driver=Goodix-TS modalias=of:NtouchscreenTnullCgoodixgt911\n'
           'device=/sys/devices/4101000.usb/usb1/1-1/1-1:1.1 driver=uvcvideo modalias=usb:v1D6Cp0103\n'
           '--- kernel log ---\nCompatibility noninteractive checks completed.\n'
           'Compatibility startup checks completed.\n').encode()
    hardware = {
        'board': 'CR0CN240319C13', 'structure': '0', 'firmware': '1.1.8.2',
        'sdio_inventory_complete': True, 'stock_wlan0': 'present',
        'sdio': [
            {'path': '/sys/devices/mmc1:0001:1', 'modalias': 'sdio:c00v02D0dA9BF', 'driver': 'bcmsdh_sdmmc'},
            {'path': '/sys/devices/mmc1:0001:2', 'modalias': 'sdio:c00v02D0dA9BF', 'driver': 'bcmsdh_sdmmc'},
            {'path': '/sys/devices/mmc1:0001:3', 'modalias': 'sdio:c02v02D0dA9BF'},
        ],
        'i2c': [
            {'path': '/sys/devices/3-0014', 'driver': 'gt9xxnew_ts'},
            {'path': '/sys/devices/3-002e'},
        ],
        'usb': [{'path': '/sys/devices/4101000.ehci0-controller/usb3/3-1', 'idVendor': '1d6c',
                 'idProduct': '0103', 'bcdDevice': '0200', 'speed': '480'}],
    }
    result = transaction.assess(request, log, stock_restored=True, stock_hardware=hardware)
    result['checks'].update(dict.fromkeys(('stock_preflight', 'staged', 'default_slot', 'inactive_slot'), 'passed'))
    result.update(model='k2-plus', kernel=KERNEL, stock_restored=True, stock_hardware=hardware)
    result['initial_assessment'] = {
        'model': 'F008', 'board': 'CR0CN240319C13', 'struct_ver': '0', 'Creality firmware': '1.1.8.2',
        'LCD': 'gc9503cv_ue_480_800', 'Touch input registered': 'gt9xxnew_ts',
        'eMMC product': 'DV4032', 'eMMC manufacturer': '0x000045', 'eMMC revision': '0x0',
        'eMMC sectors': '61071360', 'eMMC logical block size (bytes)': '512',
        'eMMC sector unit': '512 bytes (Linux sysfs)', advice.baseline.PARTITION_REPORT_STATUS: 'complete',
        **{f'eMMC partition p{index}': f'number {index}, label {label}, start {start}, sectors {sectors}'
           for index, label, start, sectors in PARTITIONS},
    }
    return result


class ReportRecommendation(unittest.TestCase):
    def setUp(self):
        raw = REGISTRY.read_bytes()
        self.registry = advice.read_registry(raw)
        self.snapshot = self.registry, hashlib.sha256(raw).hexdigest()
        self.result = known_result()

    def decide(self, result=None, snapshot=None):
        return advice.recommendation(self.result if result is None else result,
                                     self.snapshot if snapshot is None else snapshot)

    def test_fully_verified_reference_pass_needs_no_report(self):
        self.assertEqual(self.result['status'], 'passed')
        before = copy.deepcopy(self.result)
        recommendation = self.decide()
        self.assertEqual(recommendation['decision'], 'not-needed')
        self.assertEqual(self.result, before)
        self.result['report_recommendation'] = recommendation
        self.assertIn('No compatibility report is needed.', '\n'.join(advice.report_footer(self.result)))
        self.result['kernel'] = '6.18.66-k2unlocked-9.1.0'
        self.assertEqual(self.decide()['decision'], 'not-needed')  # not pinned to historical kernel hash
        self.result['kernel'] = '6.18.66-k2unlocked-2.0.0'
        self.assertEqual(self.decide()['decision'], 'request')

    def test_one_new_component_requests_report_even_when_trial_passed(self):
        self.result['initial_assessment']['eMMC revision'] = '0x1'
        self.assertEqual(self.decide()['unconfirmed'], ['udisk'])
        self.result['report_recommendation'] = self.decide()
        footer = '\n'.join(advice.report_footer(self.result))
        self.assertIn('Hardware awaiting confirmation: printer storage.', footer)
        self.assertIn('GitHub issues are public', footer)

    def test_failed_inconclusive_or_restore_not_verified_always_request(self):
        for changes in ({'status': 'failed'}, {'status': 'inconclusive'}, {'stock_restored': False}):
            result = dict(self.result, **changes)
            self.assertEqual(self.decide(result)['decision'], 'request')
        result = copy.deepcopy(self.result)
        result['checks']['inactive_slot'] = 'unknown'
        self.assertEqual(self.decide(result)['decision'], 'request')
        result = copy.deepcopy(self.result)
        result.pop('verdict_policy')
        self.assertEqual(self.decide(result)['decision'], 'request')

    def test_wrong_model_structure_board_firmware_and_truncated_evidence_never_match(self):
        for key, value in [('board', 'CR0CN240319C14'), ('structure', '1'), ('firmware', '1.1.8.9')]:
            result = copy.deepcopy(self.result)
            result['stock_hardware'][key] = value
            self.assertEqual(self.decide(result)['decision'], 'request')
        for changes in ({'model': 'k2-pro'}, {'model': 'k2'}, {'trial_inventory_stage': 'initial-only'}):
            self.assertEqual(self.decide(dict(self.result, **changes))['decision'], 'request')
        self.result['stock_hardware']['truncated'] = True
        self.assertEqual(self.decide()['decision'], 'request')

    def test_stock_release_change_only_invalidates_stock_firmware_dependent_radio(self):
        self.result['stock_hardware']['firmware'] = '1.1.8.3'
        self.result['initial_assessment']['Creality firmware'] = '1.1.8.3'
        self.assertEqual(self.decide()['unconfirmed'], ['wifi_registration'])

    def test_unknown_touch_radio_camera_and_partial_geometry(self):
        cases = [
            ('display_touch', lambda r: r['stock_hardware']['i2c'].clear()),
            ('display_touch', lambda r: r['trial_devices'].remove('i2c:goodix-gt911 driver=Goodix-TS at 0-0014')),
            ('wifi_registration', lambda r: r['trial_sdio'].pop(1)),
            ('wifi_registration', lambda r: r['stock_hardware'].update(sdio_inventory_complete=False)),
            ('chamber_camera', lambda r: r['stock_hardware']['usb'][0].update(bcdDevice='0201')),
            ('chamber_camera', lambda r: r['stock_hardware']['usb'][0].update(path='/sys/4200000.usb/usb3/3-1')),
            ('udisk', lambda r: r['initial_assessment'].update({advice.baseline.PARTITION_REPORT_STATUS: 'partial'})),
        ]
        for capability, change in cases:
            with self.subTest(capability=capability):
                result = copy.deepcopy(self.result)
                change(result)
                self.assertEqual(self.decide(result)['unconfirmed'], [capability])

    def test_physical_absence_is_not_an_unverified_radio(self):
        self.result['checks']['wifi_registration'] = 'not-applicable'
        self.result['wifi_status'] = 'not-applicable-no-radio'
        self.result['stock_hardware'].update(sdio=[], stock_wlan0='absent')
        self.assertEqual(self.decide()['decision'], 'not-needed')
        self.result['stock_hardware']['sdio_inventory_complete'] = False
        self.assertEqual(self.decide()['unconfirmed'], ['wifi_registration'])

    def test_registry_schema_provenance_duplicates_and_unknown_are_fail_open(self):
        self.assertEqual(advice.recommendation(self.result, None)['decision'], 'request')
        for raw in (b'', b'{}', b'{"schema":1,"schema":1,"reports":[]}', b'x' * 65537):
            with self.assertRaises(ValueError):
                advice.read_registry(raw)
        for key, value in [('evidence', {'kind': 'emulated', 'source': 'fixture'}),
                           ('model', 'unknown'), ('board', 'unknown')]:
            invalid = copy.deepcopy(self.registry)
            invalid['reports'][0][key] = value
            with self.assertRaises(ValueError):
                advice.read_registry(json.dumps(invalid).encode())
        self.assertEqual(advice.recommendation(self.result, ({'schema': 1, 'reports': []}, 'a' * 64))
                         ['decision'], 'request')

    def test_advisory_snapshot_is_private_bounded_and_bound_to_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            owner = Path(directory)
            package = owner / 'bundle'
            package.mkdir()
            manifest = package / 'release.json'
            manifest.write_text('{}')
            sidecar = owner / advice.SNAPSHOT
            self.assertIsNone(advice.load_snapshot(package))
            sidecar.write_text(json.dumps({'manifest_sha256': hashlib.sha256(manifest.read_bytes()).hexdigest(),
                                           'manifest_mtime_ns': manifest.stat().st_mtime_ns,
                                           'registry': REGISTRY.read_text()}))
            sidecar.chmod(0o600)
            self.assertEqual(advice.load_snapshot(package), self.snapshot)
            sidecar.chmod(0o644)
            self.assertIsNone(advice.load_snapshot(package))
            sidecar.chmod(0o600)
            # A stale same-release sidecar cannot apply to a fresh materialized
            # manifest even if invalidation failed.
            original_time = manifest.stat().st_mtime_ns
            os.utime(manifest, ns=(original_time, original_time + 1000000))
            self.assertIsNone(advice.load_snapshot(package))
            manifest.write_text('{"changed":true}')
            self.assertIsNone(advice.load_snapshot(package))
            sidecar.unlink()
            sidecar.symlink_to(REGISTRY)
            self.assertIsNone(advice.load_snapshot(package))

    def test_restored_transaction_persists_advice_before_archive_and_does_not_recompute(self):
        with tempfile.TemporaryDirectory() as directory:
            owner = Path(directory)
            owner.chmod(0o700)
            package = owner / 'bundle'
            package.mkdir(mode=0o700)
            state = package / 'state'
            state.mkdir(mode=0o700)
            manifest = package / 'release.json'
            manifest.write_text('{}')
            snapshot = owner / advice.SNAPSHOT
            snapshot.write_text(json.dumps({'manifest_sha256': hashlib.sha256(manifest.read_bytes()).hexdigest(),
                                            'manifest_mtime_ns': manifest.stat().st_mtime_ns,
                                            'registry': REGISTRY.read_text()}))
            snapshot.chmod(0o600)
            original = {'hardware': self.result['stock_hardware'], 'stock': {}}
            workflow.save_assessment(state, self.result['initial_assessment'])
            for name in ('consent.json', 'pair-stage-intent.json', 'pair-stage-verified.json',
                         'pair-restore-verified.json'):
                (state / name).write_text('{}')
            raw = copy.deepcopy(self.result)
            for name in ('model', 'kernel', 'initial_assessment', 'stock_hardware'):
                raw.pop(name)
            guard = mock.Mock()
            recover = mock.Mock()
            def collect(result):
                # Existing transaction invokes this only after restore and
                # verify_stock, before persisting its result journal.
                restore.assert_called_once()
                workflow.collect_report_recommendation(result, package, state, original, 'k2-plus', KERNEL)
            with mock.patch.object(transaction, 'restore') as restore, \
                    mock.patch.object(transaction, 'read_trial_result', return_value=raw), \
                    mock.patch.object(transaction.transaction, 'guard_context'), \
                    mock.patch('urllib.request.urlopen', side_effect=AssertionError('network')):
                result = transaction.report(state, guard, recover, lambda: True, collect=collect)
                self.assertEqual(result['report_recommendation']['decision'], 'not-needed')
                snapshot.unlink()
                again = transaction.report(state, guard, recover, lambda: True,
                                           collect=mock.Mock(side_effect=AssertionError('recomputed advice')))
            self.assertEqual(result, again)
            self.assertEqual(transaction.transaction.load(state, 'shared-trial-result.json')
                             ['report_recommendation'], result['report_recommendation'])

    def test_archive_and_report_replay_same_decision_without_registry_or_network(self):
        self.result['report_recommendation'] = self.decide()
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            state.chmod(0o700)
            with mock.patch('urllib.request.urlopen', side_effect=AssertionError('unexpected network')):
                content = workflow.build_results_archive(state, self.result, KERNEL, '0123456789ABCD')
                archive = state / 'fixture.zip'
                archive.write_bytes(content)
                restored = workflow.read_saved_result(archive)
                report = []
                workflow.show_report(restored, output=report.append)
                with zipfile.ZipFile(io.BytesIO(content)) as bundle:
                    self.assertEqual(bundle.read('summary.txt').decode().splitlines(), report)
                    self.assertLessEqual(bundle.getinfo('result.json').file_size, 16384)
                    self.assertEqual(restored['report_recommendation'], self.result['report_recommendation'])
                    self.assertEqual(restored['checks'], self.result['checks'])
                self.assertIn('No compatibility report is needed.', '\n'.join(report))
                self.assertIn('Please submit a compatibility report', '\n'.join(
                    advice.report_footer({'status': 'passed'})))
