# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise shared trial orchestration without opening devices or boot files."""
import importlib.util
import os
import struct
import zlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch

RUNTIME = Path(__file__).resolve().parents[1] / 'runtime'
with patch.object(sys, 'path', [str(RUNTIME), str(RUNTIME.parents[1] / 'shared'), *sys.path]):
    import root_slot_evidence as evidence
    import shared_workflow
    spec = importlib.util.spec_from_file_location('shared_transaction', RUNTIME / 'shared_transaction.py')
    shared = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(shared)


class SharedTransaction(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.state = Path(temporary.name)
        self.guard = Mock(return_value={'normal_slot': 'A'})
        self.candidates = {'bootB': {}, 'rootfsB': {}}
        self.release = '6.18.66-k2unlocked-0.1.0'
        self.backend = Mock()
        patcher = patch.object(shared, 'transaction', self.backend)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_invalid_or_unverified_payload_never_arms(self):
        with self.assertRaisesRegex(ValueError, 'inactive pair'):
            shared.start(self.state, self.guard, {'bootA': {}, 'rootfsA': {}}, 'k2-plus', self.release, self.backend.arm)
        self.assertEqual(self.backend.mock_calls, [])
        self.backend.stage.side_effect = OSError('interrupted write')
        progress = Mock()
        with self.assertRaisesRegex(OSError, 'interrupted write'):
            shared.start(self.state, self.guard, self.candidates, 'k2-plus', self.release, self.backend.arm,
                         progress=progress)
        self.backend.arm.assert_not_called()
        self.assertFalse(any('Go to the printer now' in entry.args[0] for entry in progress.call_args_list))

    def test_verified_staging_precedes_arming(self):
        progress = Mock()
        self.backend.stage.side_effect = lambda *_args, **kwargs: kwargs['progress']('Readback verified.')
        shared.start(self.state, self.guard, self.candidates, 'k2-plus', self.release, self.backend.arm,
                     progress=progress)
        self.assertEqual(self.backend.mock_calls, [
            call.prepare(self.state, self.guard, initial=self.guard.return_value, progress=progress, immediate_stage=True),
            call.stage(self.state, self.guard, self.candidates, progress=progress, selected_guard=None, staged_baseline=None),
            call.save(self.state, 'shared-trial-request.json', {'slot': 'B', 'mode': 'compatibility-k2-plus', 'kernel_release': self.release}),
            call.arm('B', 'compatibility-k2-plus'),
        ])
        self.guard.assert_called_once_with()
        messages = [entry.args[0] for entry in progress.call_args_list]
        self.assertEqual([message[:5] for message in messages if message.startswith('[')], ['[2/4]', '[3/4]', '[4/4]'])
        self.assertIn('Recording the current slot checksums for backup verification…', messages)
        readback = messages.index('Readback verified.')
        guidance = next(index for index, message in enumerate(messages) if 'Go to the printer now' in message)
        boot = next(index for index, message in enumerate(messages) if message.startswith('[4/4]'))
        self.assertLess(readback, guidance)
        self.assertLess(guidance, boot)

    def test_unresolved_boot_request_prevents_restore(self):
        path = self.state / 'shared-trial-request.json'
        path.touch()
        self.backend.load.return_value = {'slot': 'A', 'mode': 'compatibility-k2-pro', 'kernel_release': self.release}
        self.backend.guard_context.return_value = {'normal_slot': 'B'}
        self.backend.reconcile.side_effect = ValueError('RTC request is still active')
        with self.assertRaisesRegex(ValueError, 'still active'):
            shared.restore(self.state, self.guard, self.backend.reconcile)
        self.backend.restore.assert_not_called()
        self.backend.reconcile.side_effect = None
        shared.restore(self.state, self.guard, self.backend.reconcile)
        self.assertEqual(self.backend.mock_calls[-2:], [
            call.reconcile('A', 'compatibility-k2-pro'), call.restore(self.state, self.guard, progress=None, check_layout=None),
        ])

    def complete_trial_output(self):
        return (b'touchscreen=found\nphysical-touch-targets-result 5/5\nphysical-touch-targets-passed\n'
                b'[   1.4] panel: k2-panel-enabled=st7701_9bit_spi_dc_480_800\n'
                b'K2 compatibility check booted\nmodel=k2-plus\n'
                b'kernel=6.18.66-k2unlocked-0.1.0\nroot=/dev/mmcblk0p7\n'
                b'screen-readback-valid=1\nudisk=mounted-read-only\nwifi-radio=ap6256\nwifi-check=registered-down\n'
                b'chamber-usb=1d6c:0103 rev=0100 mode=h264-1080p15\n'
                b'uvc-capture-summary 30 frames 0 errors 2100 ms\nuvc-1080p-repeated-capture-passed\n'
                b'--- kernel log ---\nCompatibility startup checks completed.\n')

    def check_touchscreen_results(self, request, output):
        output = output.replace(b'physical-touch-targets-result 5/5\nphysical-touch-targets-passed\n', b'')
        output = output.replace(b'chamber-usb=1d6c:0103 rev=0100 mode=h264-1080p15\n'
                                b'uvc-capture-summary 30 frames 0 errors 2100 ms\nuvc-1080p-repeated-capture-passed\n', b'')
        found = shared.assess(request, output, stock_restored=True)
        self.assertEqual(found['status'], 'inconclusive')
        self.assertEqual(found['checks']['touchscreen_found'], 'passed')
        self.assertEqual(found['checks']['chamber_camera'], 'unknown')
        captured = output + (b'chamber-usb=1d6c:0103 rev=0100 mode=h264-1080p15\n'
                             b'uvc-capture-summary 30 frames 0 errors 2100 ms\n'
                             b'uvc-1080p-repeated-capture-passed\n')
        self.assertEqual(shared.assess(request, captured, stock_restored=True)['checks']['chamber_camera'], 'passed')
        hd = captured.replace(b'1080p', b'720p')
        self.assertEqual(shared.assess(request, hd, stock_restored=True)['checks']['chamber_camera'], 'unknown')
        pro = dict(request, mode='compatibility-k2-pro')
        self.assertEqual(shared.assess(pro, hd, stock_restored=True)['checks']['chamber_camera'], 'passed')
        for invalid in (hd + hd, hd.replace(b'0103', b'private')):
            self.assertEqual(shared.assess(pro, invalid, stock_restored=True)['checks']['chamber_camera'], 'unknown')
        self.assertEqual(shared.assess(pro, hd.replace(b'0 errors', b'1 errors'), stock_restored=True)['checks']['chamber_camera'], 'failed')
        timeout = captured + b'chamber-check-unavailable\n'
        self.assertEqual(shared.assess(request, timeout, stock_restored=True)['checks']['chamber_camera'], 'unknown')
        for count in (0, 3, 5):
            evidence = f'physical-touch-targets-result {count}/5\n'.encode()
            if count == 5:
                evidence += b'physical-touch-targets-passed\n'
            tapped = shared.assess(request, captured + evidence, stock_restored=True)
            self.assertEqual(tapped['status'], 'passed' if count == 5 else 'inconclusive')
            self.assertEqual(tapped['touch_targets'], count)
            self.assertEqual(tapped['checks'].get('touchscreen'), 'passed' if count == 5 else None)

        missing = shared.assess(request, output.replace(b'touchscreen=found', b'touchscreen=missing'), stock_restored=True)
        self.assertEqual(missing['status'], 'failed')
        self.assertEqual(missing['reason'], 'touchscreen-not-found')
        self.assertEqual(missing['checks']['touchscreen_found'], 'failed')

    def test_beeper_evidence_is_optional_and_never_confirms_audibility(self):
        request = {'slot': 'B', 'mode': 'compatibility-k2-plus',
                   'kernel_release': self.release, 'panel': 'st7701_9bit_spi_dc_480_800'}
        output = self.complete_trial_output()
        old = shared.assess(request, output, stock_restored=True)
        for evidence, details in (
            (b'', None),
            (b'physical-beeper-capability=unavailable\nphysical-beeper-cues-result 0/5\n',
             {'capability': 'unavailable', 'audible_confirmation': 'not-tested'}),
            (b'physical-beeper-capability=pwm-beeper\nphysical-beeper-cues-result 5/5\n',
             {'capability': 'pwm-beeper', 'audible_confirmation': 'not-tested',
              'cue_commands': 5, 'touch_targets': 5}),
            (b'physical-beeper-capability=pwm-beeper\nphysical-beeper-cues-result 0/5\n',
             {'capability': 'pwm-beeper', 'audible_confirmation': 'not-tested',
              'cue_commands': 0, 'touch_targets': 5}),
            (b'physical-beeper-capability=gpio-beeper\nphysical-beeper-cues-result 5/5\n', None),
            (b'physical-beeper-capability=pwm-beeper\nphysical-beeper-cues-result 5/4\n',
             {'capability': 'pwm-beeper', 'audible_confirmation': 'not-tested'}),
        ):
            with self.subTest(evidence=evidence):
                result = shared.assess(request, output + evidence, stock_restored=True)
                self.assertEqual(result.get('beeper'), details)
                self.assertEqual(result['status'], old['status'])
                self.assertEqual(result['checks'], old['checks'])

    def test_usb_irq_evidence_is_additive_for_all_models(self):
        evidence = (b'usb-irq-evidence=observed\nusb-irq-fallback=3\n'
                    b'usb-irq-config host=4101000.usb marker=present dt=6 bus=3\n'
                    b'usb-irq-config host=4200000.usb marker=absent dt=0 bus=1\n'
                    b'[    2.1] ehci-platform 4101000.usb: IRQ threshold 64 microframes (8000 us)\n'
                    b'[    2.2] ehci-platform 4200000.usb: IRQ threshold 1 microframes (125 us)\n'
                    b'usb-irq-sample stage=begin host=4101000.usb bus=3 irq=242 uptime=4.10 total=1000\n'
                    b'usb-irq-sample stage=end host=4101000.usb bus=3 irq=242 uptime=6.10 total=1250\n'
                    b'usb-irq-sample stage=begin host=4200000.usb bus=1 irq=243 uptime=4.10 total=20\n'
                    b'usb-irq-sample stage=end host=4200000.usb bus=1 irq=243 uptime=6.10 total=20\n')
        for model in ('k2-plus', 'k2-pro', 'k2'):
            request = {'slot': 'B', 'mode': 'compatibility-' + model, 'kernel_release': self.release}
            prior = shared.assess(request, self.complete_trial_output(), stock_restored=True)
            actual = shared.assess(request, self.complete_trial_output() + evidence, stock_restored=True)
            self.assertEqual(actual['checks'], prior['checks'])
            self.assertEqual(actual['status'], prior['status'])
            result = actual['usb_irq']
            self.assertEqual(result['global_fallback_exponent'], 3)
            camera, regular = result['controllers']
            self.assertEqual(camera['dt_threshold_exponent'], 6)
            self.assertEqual(camera['boot_selected_us'], 8000)
            self.assertIsNone(camera['effective_us'])
            self.assertEqual(camera['camera_interval'], {'irq': 242, 'elapsed_ms': 2000,
                                                         'interrupts': 250, 'interrupts_per_second': 125.0})
            self.assertEqual(regular['boot_selected_us'], 125)
            self.assertEqual(regular['camera_interval']['interrupts_per_second'], 0.0)

    def test_usb_irq_legacy_missing_ambiguous_and_counter_reset_are_unknown(self):
        legacy = shared.usb_irq_evidence(['ehci-platform 4101000.usb: IRQ threshold 1 microframes (125 us)'], [])
        self.assertFalse(legacy['capture_observed'])
        self.assertEqual(legacy['controllers'][0]['boot_selected_us'], 125)
        self.assertEqual(legacy['controllers'][0]['dt_threshold_state'], 'unknown')
        self.assertIsNone(legacy['controllers'][0]['effective_us'])
        lines = ['usb-irq-config host=4101000.usb marker=present dt=invalid bus=3',
                 'ehci-platform 4101000.usb: IRQ threshold 64 microframes (8000 us)',
                 'ehci-platform 4101000.usb: IRQ threshold 1 microframes (125 us)',
                 'usb-irq-sample stage=begin host=4101000.usb bus=3 irq=242 uptime=4.10 total=1000',
                 'usb-irq-sample stage=end host=4101000.usb bus=3 irq=242 uptime=6.10 total=999']
        row = shared.usb_irq_evidence(lines, ['usb:v1D6Cp0103 driver=uvcvideo at 4101000.usb/1'])['controllers'][0]
        self.assertIsNone(row['boot_selected_us'])
        self.assertEqual(row['dt_threshold_state'], 'invalid')
        self.assertNotIn('camera_interval', row)
        self.assertEqual(len(row['devices']), 1)
        self.assertFalse(shared.usb_irq_evidence([], [])['controllers'])

    def test_wifi_outcomes_gate_only_final_verdict(self):
        request = {'slot': 'B', 'mode': 'compatibility-k2-plus',
                   'kernel_release': self.release, 'panel': 'st7701_9bit_spi_dc_480_800'}
        output = self.complete_trial_output().replace(b'wifi-radio=ap6256\nwifi-check=registered-down\n', b'')
        statuses = {'passed': 'passed', 'failed': 'failed', 'unknown': 'inconclusive'}
        for marker, expected in shared.WIFI_OUTCOMES.items():
            evidence = b'wifi-radio=ap6256\n' if marker == 'registered-down' else b''
            result = shared.assess(request, output + evidence + f'wifi-check={marker}\n'.encode(),
                                   stock_restored=True)
            self.assertEqual(result['checks']['wifi_registration'], expected)
            self.assertEqual(result['status'], statuses[expected])
            self.assertEqual(result['checks']['startup'], 'passed')
            self.assertEqual(result['checks']['chamber_camera'], 'passed')
        stock = {'sdio': [{'modalias': 'sdio:c07vC8A1dC08D'}]}
        mismatch = shared.assess(request, self.complete_trial_output(), stock_restored=True, stock_hardware=stock)
        self.assertEqual((mismatch['status'], mismatch['wifi_status']), ('failed', 'radio-identity-mismatch'))
        missing_identity = shared.assess(request, output + b'wifi-check=registered-down\n', stock_restored=True)
        self.assertEqual((missing_identity['status'], missing_identity['wifi_status']),
                         ('inconclusive', 'probe-evidence-incomplete'))
        result = shared.assess(request, output + b'wifi-check=no-radio\n', stock_restored=True, stock_hardware=stock)
        self.assertEqual(result['wifi_status'], 'enumeration-failed')
        self.assertNotIn('wifi_radio', result)
        self.assertEqual(result['wifi_expected_stock_radio'], 'aic8800dc')
        self.assertEqual(result['checks']['wifi_registration'], 'failed')
        self.assertEqual(result['status'], 'failed')
        absent = {'sdio': [], 'sdio_inventory_complete': True, 'stock_wlan0': 'absent'}
        for hardware, status in ((absent, 'passed'), ({**absent, 'truncated': True}, 'inconclusive'),
                                 ({'sdio': []}, 'inconclusive'), ({**absent, 'stock_wlan0': 'present'}, 'inconclusive'),
                                 ({**absent, 'sdio': [{'modalias': 'sdio:c07v1234d5678'}]}, 'inconclusive')):
            result = shared.assess(request, output + b'wifi-check=no-radio\n',
                                   stock_restored=True, stock_hardware=hardware)
            self.assertEqual(result['status'], status)
            self.assertEqual(result['checks']['wifi_registration'], 'not-applicable' if status == 'passed' else 'unknown')

    def test_settled_inventory_uses_physical_sdio_functions(self):
        base = 'device=/sys/devices/platform/soc/4021000.mmc/mmc_host/mmc1/mmc1:0001/mmc1:0001:'
        aliases = ['sdio:c00v02D0dA9BF', 'sdio:c00v02D0dA9BF', 'sdio:c02v02D0dA9BF']
        early = [base + f'{i} driver=unbound modalias={alias}' for i, alias in enumerate(aliases, 1)]
        settled = [base + f'{i} driver={driver} modalias={alias}'
                   for i, (alias, driver) in enumerate(zip(aliases, ('brcmfmac', 'brcmfmac', 'unbound')), 1)]
        log = early + ['--- settled devices ---'] + settled + ['Compatibility noninteractive checks completed.']
        self.assertEqual(shared.inventory_snapshot(log)[0], 'settled')
        rows = shared.trial_sdio(log)
        self.assertEqual([(x['address'], x['driver'], x['expected_driver']) for x in rows],
                         [('mmc1:0001:1', 'brcmfmac', 'brcmfmac'),
                          ('mmc1:0001:2', 'brcmfmac', 'brcmfmac'),
                          ('mmc1:0001:3', 'unbound', None)])
        self.assertEqual(rows[2]['role'], 'Bluetooth, not required for Wi-Fi')
        self.assertNotIn('sdio:c00v02D0dA9BF driver=unbound', ' '.join(shared.trial_devices(log)))
        for interrupted in (early, early + ['--- settled devices ---'] + settled[:1]):
            self.assertEqual(shared.inventory_snapshot(interrupted)[0], 'initial-only')
            self.assertTrue(all(row['driver'] == 'unbound' for row in shared.trial_sdio(interrupted)))

    def test_settled_usb_interface_not_preprobe_duplicate(self):
        path = 'device=/sys/devices/platform/soc/4101000.usb/usb3/3-1/3-1:1.'
        alias = ' modalias=usb:v1D6Cp0103'
        early = [path + '0 driver=unbound' + alias]
        settled = [path + '0 driver=uvcvideo' + alias, path + '1 driver=unbound' + alias]
        log = early + ['--- settled devices ---'] + settled + ['Compatibility noninteractive checks completed.']
        rows = shared.trial_devices(log)
        self.assertEqual(rows, ['usb:v1D6Cp0103 driver=unbound at 4101000.usb/1 interface 1.1',
                                'usb:v1D6Cp0103 driver=uvcvideo at 4101000.usb/1 interface 1.0'])

    def test_aic_required_secondary_and_initial_only(self):
        path = 'device=/sys/devices/platform/soc/4021000.mmc/mmc_host/mmc1/mmc1:aed9/mmc1:aed9:'
        rows = [path+'1 driver=unbound modalias=sdio:c07vC8A1dC08D',
                path+'2 driver=unbound modalias=sdio:c07vC8A1dC18D']
        self.assertEqual(shared.inventory_snapshot(rows)[0], 'initial-only')
        self.assertEqual([x['expected_driver'] for x in shared.trial_sdio(rows)], ['aicwf_sdio', 'aicbsp_sdio'])
        self.assertTrue(all(x['driver']=='unbound' for x in shared.trial_sdio(rows)))

    def test_report_requires_verified_stock_and_complete_matching_output(self):
        request = {'slot': 'B', 'mode': 'compatibility-k2-plus',
                   'kernel_release': '6.18.66-k2unlocked-0.1.0'}
        request['panel'] = 'st7701_9bit_spi_dc_480_800'
        output = self.complete_trial_output()
        with self.assertRaisesRegex(ValueError, 'Stock restoration'):
            shared.assess(request, output, stock_restored=False)
        for log, status in ((output, 'passed'), (b'', 'inconclusive'),
                            (output.replace(b'physical-touch-targets-passed', b'dropped'), 'inconclusive'),
                            (output.replace(b'spi_dc', b'spi_tjc'), 'failed'),
                            (output.replace(b'k2-panel-enabled', b'no-panel'), 'inconclusive'),
                            (output + b'physical-touch-targets-result 5/5\nphysical-touch-targets-passed\n', 'inconclusive'),
                            (output.replace(b'model=k2-plus', b'model=k2-pro'), 'failed'),
                            (output.split(b'Compatibility startup')[0], 'inconclusive'),
                            (output.replace(b'p7', b'p6'), 'failed'),
                            (output + b'root=/dev/mmcblk0p7\n', 'failed'),
                            (output + b'[    1.0] Kernel panic\n', 'failed')):
            with self.subTest(status=status, log=log):
                self.assertEqual(shared.assess(request, log, stock_restored=True)['status'], status)
        with self.assertRaisesRegex(ValueError, 'exceeds its bound'):
            shared.assess(request, bytes(133 * 1024), stock_restored=True)

        journal_state = 'mounted-read-only-journal-recovery-required'
        for mount, verdict in (('mounted-read-only', 'passed'), (journal_state, 'passed'),
                               ('read-only-mount-failed', 'failed')):
            result = shared.assess(request, output.replace(b'udisk=mounted-read-only\n', f'udisk={mount}\n'.encode()), stock_restored=True)
            self.assertEqual(result['status'], verdict)
            self.assertNotIn('udisk_mount', result)
            self.assertEqual(result['checks']['udisk'], 'passed' if verdict == 'passed' else 'failed')

        self.check_required_evidence(request, output)

        earliest = b'checkpoint=ram-workspace\n'
        early = shared.assess(request, earliest, stock_restored=True)
        self.assertEqual((early['status'], early['checks']['boot'], early['last_checkpoint']),
                         ('inconclusive', 'passed', 'ram-workspace'))
        rejected = shared.assess(request, earliest + b'trial-arguments=invalid\n', stock_restored=True)
        self.assertEqual((rejected['status'], rejected['reason']), ('failed', 'invalid-trial-arguments'))
        partial = shared.assess(request, output.split(b'Compatibility startup')[0], stock_restored=True)
        self.assertEqual(partial['checks']['device_tree'], 'passed')
        self.assertEqual(partial['checks']['startup'], 'unknown')
        wrong_slot = shared.assess(request, output.replace(b'p7', b'p6'), stock_restored=True)
        self.assertEqual(wrong_slot['checks']['test_filesystem'], 'failed')
        self.assertEqual(wrong_slot['checks']['device_tree'], 'passed')

        self.check_touchscreen_results(request, output)

    def check_required_evidence(self, request, output):
        for old, new, verdict in ((b'udisk=mounted-read-only\n', b'', 'inconclusive'),
                                  (b'udisk=mounted-read-only\n', b'udisk=read-only-mount-failed\nudisk-probe-reason=timeout\n', 'inconclusive'),
                                  (b'0 errors', b'1 errors', 'failed'),
                                  (b'uvc-capture-summary 30 frames 0 errors 2100 ms\n', b'', 'inconclusive'),
                                  (b'screen-readback-valid=1', b'screen-readback-valid=0', 'failed'),
                                  (b'--- kernel log ---\n', b'', 'inconclusive')):
            self.assertEqual(shared.assess(request, output.replace(old, new), stock_restored=True)['status'], verdict)

    def test_root_slot_evidence_keeps_only_committed_records(self):
        image = self.state / 'sparse-root'
        size = evidence.storage.PAYLOADS['rootfsB'][1]
        offset = size - evidence.WINDOW
        with image.open('wb') as device:
            device.write(b'unchanged-root-image')
            device.truncate(size)

        def open_fixture(target, normal_slot=None):
            self.assertEqual(target, 'rootfsB')
            self.assertIn(normal_slot, (None, 'A'))
            return os.open(image, os.O_RDONLY if normal_slot is None else os.O_RDWR)

        with patch.object(evidence.storage, 'block_open', side_effect=open_fixture):
            evidence.reserve(self.state, 'A', {'size': 4096})
            journal = evidence.transaction.load(self.state, evidence.JOURNAL)
            nonce = bytes.fromhex(journal['nonce'])
            with image.open('rb+') as device:
                self.assertEqual(device.read(20), b'unchanged-root-image')
                for index, tag in enumerate((nonce, bytes(16), nonce)):
                    content = (f'checkpoint={index}' + chr(10)).encode()
                    checksum = zlib.crc32(content) ^ (index == 2)
                    header = struct.pack('<16s16sII', b'K2ROOTRECv1', tag, len(content), checksum)
                    device.seek(offset + evidence.PAGE + index * evidence.RECORD)
                    device.write(header.ljust(evidence.PAGE, bytes(1)) + content)
            evidence.collect(self.state, 'A')
            evidence.collect(self.state, 'A')
        self.assertEqual((self.state / evidence.FILES[0]).read_bytes(), b'checkpoint=0' + bytes([10]))
        self.assertFalse((self.state / evidence.FILES[1]).exists())
        self.assertFalse((self.state / evidence.FILES[2]).exists())

    def validate_trial_arguments(self, arguments):
        source = (RUNTIME / 'shared-trial/init').read_text()
        start = source.index('trial=\nexpected=')
        parser = source[start:source.index('checking_arguments=0', start)]
        parser = parser.replace('$(cat /proc/cmdline)', '$*')
        return subprocess.run(['sh', '-efuc', parser, 'trial-arguments', *arguments],
                              capture_output=True, text=True).returncode

    def test_trial_accepts_the_shared_image_init_argument(self):
        for model, root in (('k2-plus', '6'), ('k2-pro', '7'), ('k2', '7')):
            arguments = ['k2_compatibility=1', f'k2_compat_model={model}',
                         f'root=/dev/mmcblk0p{root}', 'rootfstype=squashfs',
                         'init=/sbin/init', 'rdinit=/init']
            self.assertEqual(self.validate_trial_arguments(arguments), 0)
            self.assertEqual(self.validate_trial_arguments(arguments + ['init=/sbin/init']), 0)
            for conflict in ('init=/init', 'init=/bin/sh', 'init=', 'root=/dev/mmcblk0p6',
                             'rdinit=/init', 'rootfstype=squashfs'):
                self.assertNotEqual(self.validate_trial_arguments(arguments + [conflict]), 0)
            self.assertNotEqual(self.validate_trial_arguments(['init=/bin/sh', *arguments]), 0)
            self.assertNotEqual(self.validate_trial_arguments([x for x in arguments if not x.startswith('init=')]), 0)

    def test_chamber_report_tracks_selected_device_not_last_usb_node(self):
        source = (RUNTIME / 'shared-trial/init').read_text()
        probe = source[source.index('chamber_check() ('):source.index('    grep -E "ehci_hcd:')]
        probe = probe.replace('/sys/', str(self.state) + '/') + ')\nexpected=k2-pro\nchamber_check'
        for index, host in enumerate(('4101000.usb', '4200000.usb')):
            video = self.state / f'class/video4linux/video{index}'
            video.mkdir(parents=True)
            usb = self.state / host / 'usb1/1-1'
            (usb / 'interface').mkdir(parents=True)
            (video / 'device').symlink_to(usb / 'interface')
            (video / 'index').write_text('0')
            (video / 'k2_camera_modes').write_text('h264-720p15')
            for name, value in [('devpath', '1'), ('speed', '480'), ('idVendor', '1d6c'),
                                ('idProduct', '0103' if not index else 'ffff'), ('bcdDevice', '0100')]:
                (usb / name).write_text(value)
        result = subprocess.check_output(['sh', '-efuc', probe], text=True)
        self.assertEqual(result.strip(), 'chamber-usb=1d6c:0103 rev=0100 mode=h264-720p15')

    def test_inventory_includes_unbound_radio_without_usb_serial(self):
        source = (RUNTIME / 'shared-trial/init').read_text()
        probe = source[source.index('hardware_inventory() ('):source.index('\nhardware_inventory 2>/dev/null')]
        node = self.state / 'bus/sdio/devices/mmc1:0001:1'
        node.mkdir(parents=True)
        (node / 'modalias').write_text('sdio:c00v02D0dA9BF')
        (node / 'serial').write_text('private')
        command = probe.replace('/sys/', str(self.state) + '/') + '\nhardware_inventory 2>/dev/null'
        output = subprocess.check_output(['sh', '-efuc', command], text=True)
        self.assertIn('driver=unbound modalias=sdio:c00v02D0dA9BF', output)
        self.assertNotIn('private', output)

    def test_touchscreen_probe_uses_direct_multitouch_capabilities(self):
        source = (RUNTIME / 'shared-trial/init').read_text()
        probe = source[source.index('touchscreen_found() ('):source.index('\ntouchscreen=missing')]
        probe = probe.replace('/sys/class/input', str(self.state))
        command = ['sh', '-efuc', probe + '\ntouchscreen_found']
        self.assertEqual(subprocess.run(command).returncode, 1)
        device = self.state / 'event0/device'
        (device / 'capabilities').mkdir(parents=True)
        (device / 'properties').write_text('2\n')
        (device / 'capabilities/ev').write_text('b\n')
        (device / 'capabilities/abs').write_text('600000 0\n')
        self.assertEqual(subprocess.run(command).returncode, 0)
        (device / 'properties').write_text('1\n')
        self.assertEqual(subprocess.run(command).returncode, 1)
        # Register the sound input device before the actual touchscreen.
        (device / 'properties').write_text('0\n')
        (device / 'capabilities/ev').write_text('40001\n')
        (device / 'capabilities/abs').write_text('0\n')
        self.assertEqual(subprocess.run(command).returncode, 1)
        actual = self.state / 'event1/device'
        (actual / 'capabilities').mkdir(parents=True)
        (actual / 'properties').write_text('2\n')
        (actual / 'capabilities/ev').write_text('b\n')
        (actual / 'capabilities/abs').write_text('600000 0\n')
        self.assertEqual(subprocess.run(command).returncode, 0)

    def test_persistent_evidence_is_private_bounded_and_link_safe(self):
        self.backend.state_directory.return_value = self.state
        log = self.state / 'shared-trial.log'
        self.assertEqual(shared.read_evidence(self.state), b'')
        log.write_bytes(b'trial evidence')
        log.chmod(0o600)
        self.assertEqual(shared.read_evidence(self.state), b'trial evidence')
        log.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            shared.read_evidence(self.state)
        log.chmod(0o600)
        log.write_bytes(bytes(133 * 1024))
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            shared.read_evidence(self.state)
        log.rename(self.state / 'other')
        log.symlink_to('other')
        with self.assertRaises(OSError):
            shared.read_evidence(self.state)

    def test_report_waits_for_full_stock_verification_and_can_retry(self):
        (self.state / 'pair-stage-intent.json').touch()
        (self.state / 'pair-stage-verified.json').touch()
        (self.state / 'consent.json').touch()
        self.backend.state_directory.return_value = self.state
        self.backend.load.side_effect = [
            FileNotFoundError, FileNotFoundError, {'slot': 'B', 'mode': 'compatibility-k2-plus', 'kernel_release': self.release}, {},
        ]
        verification = Mock(side_effect=[False, True])
        progress = Mock()
        with patch.object(shared, 'restore') as recover, patch.object(shared, 'read_evidence', return_value=b''):
            with self.assertRaisesRegex(ValueError, 'recovery state has been retained'):
                shared.report(self.state, self.guard, self.backend.reconcile, verification)
            self.backend.save.assert_not_called()
            recorded = shared.report(self.state, self.guard, self.backend.reconcile, verification,
                                     manual_recovery=True, progress=progress)
            self.assertEqual(recover.call_count, 2)
        self.assertEqual(progress.call_args_list, [
            call('Verifying recovery before preparing the report…'),
            call('Reading the test startup log…'),
        ])
        self.assertEqual(recorded['status'], 'inconclusive')
        self.assertEqual(recorded['reason'], 'missing-trial-evidence')
        self.assertTrue(recorded['stock_restored'])
        self.assertTrue(recorded['manual_recovery'])
        self.assertEqual(recorded['checks']['default_slot'], 'passed')
        self.assertEqual(recorded['checks']['stock_preflight'], 'passed')
        self.assertEqual(recorded['checks']['staged'], 'passed')
        self.assertEqual(recorded['checks']['boot'], 'unknown')
        self.assertEqual(recorded['checks']['evidence_log'], 'unknown')
        self.backend.save.assert_called_once_with(self.state, 'shared-trial-result.json', recorded)

    def test_stock_expected_radio_failure_is_saved_and_replayed(self):
        request = {'slot': 'B', 'mode': 'compatibility-k2-plus', 'kernel_release': self.release,
                   'panel': 'st7701_9bit_spi_dc_480_800'}
        stock = {'hardware': {'sdio': [{'modalias': 'sdio:c00v02D0dA9BF'}]}}
        for name in ('pair-stage-intent.json', 'pair-stage-verified.json', 'pair-restore-verified.json', 'consent.json'):
            (self.state / name).touch()
        self.backend.state_directory.return_value = self.state
        self.backend.load.side_effect = [FileNotFoundError, request, stock]
        output = self.complete_trial_output().replace(b'wifi-check=registered-down', b'wifi-check=no-radio')
        output += (b'usb-irq-evidence=observed\nusb-irq-fallback=3\n'
                   b'usb-irq-config host=4101000.usb marker=present dt=6 bus=3\n'
                   b'ehci-platform 4101000.usb: IRQ threshold 64 microframes (8000 us)\n'
                   b'usb-irq-sample stage=begin host=4101000.usb bus=3 irq=242 uptime=4.10 total=1000\n'
                   b'usb-irq-sample stage=end host=4101000.usb bus=3 irq=242 uptime=6.10 total=1250\n')
        with patch.object(shared, 'restore'), patch.object(shared, 'newest_evidence', return_value=output):
            recorded = shared.report(self.state, self.guard, self.backend.reconcile, lambda: True)
        self.assertEqual((recorded['status'], recorded['reason']), ('failed', 'wifi-registration-failed'))
        self.assertEqual(recorded['verdict_policy'], shared.VERDICT_POLICY)
        self.assertEqual(recorded['checks']['chamber_camera'], 'passed')
        self.backend.save.assert_called_once_with(self.state, 'shared-trial-result.json', recorded)
        self.backend.load.side_effect = None
        self.backend.load.return_value = recorded
        replayed = shared.report(self.state, self.guard, self.backend.reconcile, lambda: True)
        self.assertEqual(replayed, recorded)
        rendered = []
        shared_workflow.describe_usb_irq(replayed, rendered)
        report = '\n'.join(rendered)
        self.assertIn('DT configured 8000 µs, driver selected at boot 8000 µs; live register not read.', report)
        self.assertIn('250 interrupts in 2.00 s (125.00/s)', report)

    def test_retries_use_saved_peripheral_versions(self):
        (self.state / 'pair-stage-intent.json').touch()
        (self.state / 'pair-restore-verified.json').touch()
        self.backend.state_directory.return_value = self.state
        self.backend.load.side_effect = FileNotFoundError
        collect = Mock(side_effect=lambda result: result.update(connected_mcu_versions={'mcu': 'fixture'}))
        saved = shared.report(self.state, self.guard, self.backend.reconcile, lambda: True, collect=collect)
        self.backend.load.side_effect = None
        self.backend.load.return_value = saved
        retry = shared.report(self.state, self.guard, self.backend.reconcile, lambda: True, collect=collect)
        collect.assert_called_once()
        self.assertEqual(retry['connected_mcu_versions'], {'mcu': 'fixture'})

    def test_report_with_no_staging_does_not_restore_a_slot(self):
        self.backend.state_directory.return_value = self.state
        self.backend.load.side_effect = FileNotFoundError
        with patch.object(shared, 'restore') as recover:
            recorded = shared.report(self.state, self.guard, self.backend.reconcile, lambda: True)
        recover.assert_not_called()
        self.assertEqual(recorded['reason'], 'trial-not-requested')

    def test_keep_staged_clears_request_without_restoring_and_keeps_its_own_result(self):
        request = {'slot': 'B', 'mode': 'compatibility-k2-plus', 'kernel_release': self.release}
        for name in ('pair-stage-verified.json', 'shared-trial-request.json'):
            (self.state / name).touch()
        self.backend.state_directory.return_value = self.state
        self.backend.guard_context.return_value = {'normal_slot': 'A'}
        self.backend.load.side_effect = [FileNotFoundError, request, request, {}]
        with patch.object(shared, 'restore') as recover, patch.object(shared, 'read_evidence', return_value=b''):
            recorded = shared.report(self.state, self.guard, self.backend.reconcile, lambda: True, keep_staged=True)
        recover.assert_not_called()
        self.backend.reconcile.assert_called_once_with('B', request['mode'])
        self.assertFalse(recorded['stock_restored'])
        self.assertTrue(recorded['test_slot_kept'])
        self.assertTrue(recorded['temporary_handler_cleared'])
        self.assertEqual(recorded['checks']['default_slot'], 'passed')
        self.backend.save.assert_called_once_with(self.state, shared.STAGED_RESULT, recorded)

    def test_report_uses_early_log_when_full_startup_log_is_missing(self):
        (self.state / 'pair-stage-intent.json').touch()
        self.backend.state_directory.return_value = self.state
        self.backend.load.side_effect = [
            FileNotFoundError, {'slot': 'B', 'mode': 'compatibility-k2-plus', 'kernel_release': self.release}, {},
        ]
        checkpoint = self.state / 'shared-checkpoint.log'
        checkpoint.write_text('checkpoint=ram-workspace\ncheckpoint=trial-arguments\n'
                              'K2 compatibility check booted\nkernel=' + self.release + '\n')
        checkpoint.chmod(0o600)
        result = shared.report(self.state, self.guard, self.backend.reconcile, lambda: True)
        self.assertEqual(result['status'], 'inconclusive')
        self.assertEqual(result['last_checkpoint'], 'trial-arguments')
        self.assertEqual(result['checks']['boot'], 'passed')
        self.assertEqual(result['checks']['test_filesystem'], 'unknown')

    def test_newest_alternating_checkpoint_and_legacy_preference(self):
        self.backend.state_directory.return_value = self.state
        first = self.state / 'shared-checkpoint.log'
        second = self.state / 'shared-device-tree.log'
        for path, content in ((first, b'checkpoint-sequence=9\ncheckpoint=touch-start\n'),
                              (second, b'checkpoint-sequence=8\ncheckpoint=camera-done\n')):
            path.write_bytes(content)
            path.chmod(0o600)
        self.assertEqual(shared.newest_evidence(self.state), first.read_bytes())
        first.unlink()  # collector omitted a torn record
        self.assertEqual(shared.newest_evidence(self.state), second.read_bytes())
        first.write_bytes(b'checkpoint=ram-workspace\n')
        first.chmod(0o600)
        second.write_bytes(b'checkpoint=device-tree\n')
        self.assertEqual(shared.newest_evidence(self.state), second.read_bytes())
        final = self.state / 'shared-trial.log'
        final.write_bytes(b'Compatibility startup checks completed.\n')
        final.chmod(0o600)
        self.assertEqual(shared.newest_evidence(self.state), final.read_bytes())

    def test_automatic_checks_available_before_touch(self):
        request = {'slot': 'B', 'mode': 'compatibility-k2-pro',
                   'kernel_release': self.release, 'panel': 'st7701_9bit_mipi_tjc_480_800'}
        output = (b'K2 compatibility check booted\nmodel=k2-pro\nroot=/dev/mmcblk0p7\n'
                  b'kernel=6.18.66-k2unlocked-0.1.0\ntouchscreen=found\n'
                  b'k2-panel-enabled=st7701_9bit_mipi_tjc_480_800\n'
                  b'wifi-radio=aic8800dc\nwifi-check=registered-down\nudisk=mounted-read-only\n'
                  b'chamber-usb=1d6c:0103 rev=0200 mode=h264-720p15\n'
                  b'uvc-capture-summary 30 frames 0 errors 2000 ms\n'
                  b'uvc-720p-repeated-capture-passed\n'
                  b'device=/sys/devices/platform/soc/2502c00.i2c/i2c-0/0-0014 driver=Goodix-TS modalias=of:NtouchscreenTnullCgoodixgt911 \n'
                  b'--- kernel log ---\nCompatibility noninteractive checks completed.\n'
                  b'checkpoint=touch-start\ncheckpoint-sequence=11\n')
        result = shared.assess(request, output, stock_restored=True)
        self.assertEqual(result['status'], 'inconclusive')
        self.assertEqual(result['last_checkpoint'], 'touch-start')
        for check in ('startup', 'kernel_log', 'device_tree', 'panel', 'touchscreen_found', 'wifi_registration', 'udisk', 'chamber_camera'):
            self.assertEqual(result['checks'][check], 'passed', check)
        self.assertIn('i2c:goodix-gt911 driver=Goodix-TS at 0-0014', result['trial_devices'])

    def test_only_verified_restored_backup_files_are_removed(self):
        for name in ('pair-stage-intent.json', 'pair-restore-verified.json'):
            (self.state / name).touch()
        backup = self.state / 'pair-backup'
        backup.mkdir(mode=0o700)
        boot = backup / 'bootB.backup'
        boot.touch(mode=0o600)
        unknown = backup / 'other'
        unknown.touch(mode=0o600)
        self.backend.state_directory.side_effect = lambda path: path
        self.backend.load.return_value = {'stock_restored': True}
        self.backend.guard_context.return_value = {'normal_slot': 'A'}
        with self.assertRaisesRegex(ValueError, 'Unknown or unsafe'):
            shared.discard_restored_backups(self.state, self.guard)
        self.assertTrue(boot.exists())
        unknown.unlink()
        shared.discard_restored_backups(self.state, self.guard)
        shared.discard_restored_backups(self.state, self.guard)
        self.assertFalse(backup.exists())
        self.backend.guard_context.assert_called_with(self.state, self.guard, all_payloads=True)
