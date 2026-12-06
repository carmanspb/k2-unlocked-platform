# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Paired start/report on disposable files with simulated boot state only."""
import copy
import hashlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
import zipfile
from unittest import mock

import test_kernel_test_pair_transaction as fixtures

load, ROOT = fixtures.load, fixtures.ROOT


class PairedWorkflow(fixtures.PairFixture, unittest.TestCase):
    def prepare_workflow_evidence(self, before, capture):
        self.candidate = self.candidates()
        self.private_bytes(self.root / 'boot.img', self.candidate['bootB']['path'].read_bytes())
        self.private_bytes(self.root / 'rootfs.squashfs', self.candidate['rootfsB']['path'].read_bytes())
        self.candidate['bootB']['path'] = self.root / 'boot.img'
        self.candidate['rootfsB']['path'] = self.root / 'rootfs.squashfs'
        self.real_usb_check = self.engine.check_usb_host_role
        self.private_bytes(self.root / 'pair_transaction.py', (ROOT / 'shared/pair_transaction.py').read_bytes())
        self.write_json('qualification.json', self.q)
        self.write_json('release.json', {'files': {'boot.img': self.candidate['bootB']['sha256'],
                                                  'rootfs.squashfs': self.candidate['rootfsB']['sha256']}})
        self.write_json('pair-route-evidence.json', dict(schema=1, purpose='stock-one-shot-recovery-control',
            serial_number=before['serial_number'], normal_slot='A', stock_kernel_sha256=before['kernel_sha256'],
            stock_tree_fingerprint=self.q['stock_tree_fingerprint'], stock_boot_values=self.original_environment,
            observed_stock_root='/dev/mmcblk0p6',
            one_shot_boot_verified=True, request_consumed_verified=True, normal_slot_unchanged=True,
            stock_power_cycle_return_verified=True, default_payloads_preserved=True))
        self.write_json('pair-route.json', dict(schema=1, model='k2-plus', normal_slot='A',
            mechanism='rtc-bootloader-one-shot', updates=self.updates, stock_boot_values=self.original_environment,
            stock_one_shot_control_passed=True, stock_power_cycle_control_passed=True,
            evidence_sha256=hashlib.sha256((self.root / 'pair-route-evidence.json').read_bytes()).hexdigest()))
        for patch in (mock.patch.object(self.base, 'capture', side_effect=capture),
                      mock.patch.object(self.storage, 'block_usage', return_value=({'179:6'}, set())),
                      mock.patch.object(self.control, 'check_location'),
                      mock.patch.object(self.engine, 'stock_tree_fingerprint', return_value=self.q['stock_tree_fingerprint']),
                      mock.patch.object(self.engine, 'payloads', return_value=self.candidate),
                      mock.patch.object(self.engine, 'running_process_names', return_value={'fixture-service'}),
                      mock.patch.object(self.engine, 'check_usb_host_role'),
                      mock.patch.object(self.engine.subprocess, 'Popen'),
                      mock.patch.object(self.engine.os, 'sync')):
            result = patch.start(); self.addCleanup(patch.stop)
            if patch.attribute == 'Popen':
                self.reboot = result
        sample = self.guard()
        # Compute the independently qualified geometry exactly as the live guard.
        sample['layout_sha256'] = self.storage.qualify_layout(self.layouts, self.layouts, 'A', '/dev/mmcblk0p6',
                                                              before['boot_settings'], {'179:6'}, set())['layout_sha256']
        self.proof = dict(sample, schema=1, purpose='stock-paired-recovery-control', qualified=True,
                          mac_address=self.q['stock_mac'], boot_environment_sha256=self.control.env_hashes(),
                          transaction_source_sha256=hashlib.sha256((ROOT / 'shared/pair_transaction.py').read_bytes()).hexdigest())
        self.write_json('pair-recovery.json', self.proof)
        self.receipt = dict(accepted=True, purpose=self.engine.PURPOSE, serial_number=before['serial_number'],
                            candidate_sha256=self.candidate['bootB']['sha256'],
                            rootfs_candidate_sha256=self.candidate['rootfsB']['sha256'])

    def prepare_workflow_models(self, set_env):
        self.logs = {'early': b'minimal-linux-rootfs-entered\n',
                     'final': b'kernel-release-6.18.66-k2-unlocked-minimal\nminimal-linux-base-ready\n'
                              b'K2 minimal root policy accepted read-only external root\n'
                              b'Run /usr/sbin/k2-minimal-init as init process\n'
                              b'VFS: Mounted root (squashfs filesystem) readonly on device 179:7.\n'
                              b'minimal-linux-reboot-requested\n'}
        tools = SimpleNamespace(recover_record=lambda image, final=False: self.logs['final' if final else 'early'])
        flag = mock.Mock()
        flag.read_text.side_effect = lambda: self.flag
        flag.write_text.side_effect = lambda value: setattr(self, 'flag', '0x5f')
        self.legacy = SimpleNamespace(UPDATES=self.updates, FLAG=flag, idle=mock.Mock(),
            trial_progress=mock.Mock(), print_trial_result=mock.Mock(),
            environment=lambda: dict(self.environment), set_environment=mock.Mock(side_effect=set_env),
            read_json=lambda path: json.loads(path.read_text()),
            qualified_stock=lambda package, current: self.q,
            read_block=lambda path, size, minor: self.files['bootB'].read_bytes() if minor == 5 else b'fixture-env',
            SIZE=self.storage.PAYLOADS['bootB'][1], OFFSET=self.storage.CHUNK, PAGE=4096,
            B='/dev/mmcblk0p5', slot_tools=lambda package: tools,
            save_bytes=lambda path, data: self.private_bytes(path, data))
        with mock.patch.dict(sys.modules, baseline=self.base, pair_storage=self.storage,
                             pair_transaction=self.tx, workflow=self.legacy):
            self.control = load('paired_control', 'pair_control.py')
        with mock.patch.dict(sys.modules, baseline=self.base, pair_storage=self.storage, pair_transaction=self.tx,
                             workflow=self.legacy, pair_control=self.control, pair_image=self.image_guard,
                             pair_recovery=self.recovery):
            self.engine = load('paired_workflow', 'pair_workflow.py')

    def setUp(self):
        super().setUp()
        self.package = self.root
        self.base = load('paired_baseline', 'baseline.py')
        self.recovery = load('paired_recovery', 'pair_recovery.py')
        self.image_guard = load('paired_image', 'pair_image.py')
        self.boot_id, self.flag = 'original-boot', '0x0'
        self.environment = {'bootcmd': 'run setargs_nand boot_normal',
                            'boot_normal': 'sunxi_flash read 43000000 ${boot_partition};bootm 43000000',
                            'boot_partition': 'bootA', 'root_partition': 'rootfsA', 'boot_fastboot': 'fastboot',
                            'setargs_nand': 'setenv bootargs root=${nand_root} ro', 'nand_root': '/dev/ubiblock0_5'}
        self.original_environment = dict(self.environment)
        self.updates = {'k2_diag_load': 'sunxi_flash read 43000000 bootB',
                        'k2_diag_boot': 'setenv bootargs ${bootargs} k2_diagnostic_trial=1; bootm 43000000',
                        'boot_fastboot': 'run k2_diag_load k2_diag_boot'}
        self.layouts = {}
        start = 2048
        for name, (minor, size) in self.storage.PAYLOADS.items():
            self.layouts['mmcblk0p' + str(minor)] = dict(label=name, partition=str(minor), start=str(start),
                                                       size=str(size // 512), dev='179:' + str(minor), ro='0')
            start += size // 512
        def capture(**kwargs):
            return {'schema': 2, 'errors': [], 'model': 'Fixture K2 Plus', 'kernel': 'stock-fixture',
                    'serial_number': '00000000000001', 'root': '/dev/mmcblk0p6', 'boot_id': self.boot_id,
                    'network': {'wlan0': {'address': '02:00:00:00:00:01'}}, 'partitions': copy.deepcopy(self.layouts),
                    'boot_settings': {key: self.environment[key] for key in
                                      ('bootcmd', 'boot_normal', 'boot_partition', 'root_partition', 'boot_fastboot')},
                    'kernel_sha256': {name: digest for name, digest in self.tx.inventory_hashes().items() if name.startswith('boot')}}
        self.capture = capture
        before = capture()
        self.q = dict(stock=before, normal_slot='A', stock_mac='02:00:00:00:00:01',
                      stock_tree_fingerprint={'fixture': True}, kernel_build='6.18.66-k2-unlocked-minimal',
                      required_stock_processes=['fixture-service'])
        def set_env(values):
            self.assertTrue(set(values) <= set(self.updates))
            for key, value in values.items():
                if value is None:
                    self.environment.pop(key, None)
                else:
                    self.environment[key] = value
        self.prepare_workflow_models(set_env)
        self.prepare_workflow_evidence(before, capture)

    def private_bytes(self, path, data):
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as out:
            out.write(data)

    def write_json(self, name, value):
        (self.root / name).write_text(json.dumps(value))
        (self.root / name).chmod(0o600)

    def evidence_file(self, name):
        result = json.loads((self.root / 'report.json').read_text())
        return self.root / result['private_evidence_directory'] / name

    def begin(self):
        self.assertTrue(self.engine.preflight(self.package, self.state)['safe_to_trial'])
        self.tx.save(self.state, 'consent.json', self.receipt)

    def start_trial(self):
        self.begin()
        self.assertEqual(self.engine.start(self.package, self.state, self.receipt), 0)
        self.assertEqual(self.flag, '0x5f')
        self.reboot.assert_called_once()

    def return_to_stock(self):
        self.flag, self.boot_id = '0x0', 'returned-stock-boot'

    def test_lost_output_cannot_strand_an_authorized_one_shot(self):
        self.begin()
        with mock.patch('builtins.print', side_effect=BrokenPipeError('disconnected SSH output')):
            self.assertEqual(self.engine.start(self.package, self.state, self.receipt), 0)
        self.assertEqual(self.flag, '0x5f')
        self.reboot.assert_called_once()
        self.assertEqual(self.environment['boot_partition'], 'bootA')
        self.assertFalse((self.state / 'paired-error.json').exists())

    def test_start_report_restores_both_payloads_and_normal_boot_then_cleans(self):
        self.start_trial()
        self.assertEqual(self.environment['boot_partition'], 'bootA')
        self.assertEqual(self.environment['root_partition'], 'rootfsA')
        self.assertEqual(self.environment['nand_root'], '/dev/ubiblock0_5')
        self.return_to_stock()
        self.assertEqual(self.engine.report(self.package, self.state), 0)
        self.assert_originals()
        self.assertEqual(self.environment, self.original_environment)
        self.assertFalse(self.state.exists())
        self.assertFalse((self.package / 'private-evidence').exists())
        self.assertEqual(json.loads((self.root / 'report.json').read_text())['status'], 'passed')
        self.legacy.print_trial_result.assert_called_once_with('passed', True)

    def test_unconsumed_request_routes_original_stock_before_any_restore_write(self):
        self.start_trial()
        before = list(self.writes)
        self.assertEqual(self.engine.report(self.package, self.state), 1)
        self.assertEqual(self.writes, before)
        self.assertEqual(self.environment['boot_fastboot'], 'run boot_normal')
        self.assertTrue((self.state / 'pair-backup/rootfsB.backup').exists())
        self.return_to_stock()
        self.assertEqual(self.engine.report(self.package, self.state), 1)
        self.assertEqual(json.loads((self.root / 'report.json').read_text())['status'], 'cancelled')
        self.assert_originals()

    def test_failed_second_stage_never_arms_boot_and_report_restores_both(self):
        self.begin()
        real_write = self.tx.write_payload
        def interrupted(name, *args, **kwargs):
            if name == 'rootfsB':
                raise OSError('simulated interrupted rootfs stage')
            return real_write(name, *args, **kwargs)
        with mock.patch.object(self.tx, 'write_payload', side_effect=interrupted), self.assertRaises(OSError):
            self.engine.start(self.package, self.state, self.receipt)
        self.reboot.assert_not_called()
        self.legacy.FLAG.write_text.assert_not_called()
        self.assertEqual(self.engine.report(self.package, self.state), 1)
        self.assert_originals()
        self.assertEqual(self.environment, self.original_environment)

    def test_missing_paired_proof_blocks_preflight_without_writes_or_boot(self):
        self.write_json('pair-recovery.json', dict(self.proof, purpose='kernel-only'))
        self.assertFalse(self.engine.preflight(self.package, self.state)['safe_to_trial'])
        self.assertEqual(self.writes, [])
        self.assertEqual(self.engine.report(self.package, self.state), 1)
        self.assertFalse(self.state.exists())

    def test_changed_stock_regulatory_settings_block_staging(self):
        expected = {'country': 'CN', 'ccode': 'CN', 'revision': 38,
                    'source': 'stock-wl-country', 'global_country': '00'}
        self.q['stock_regulatory'] = expected
        self.write_json('qualification.json', dict(self.q, stock_regulatory=expected))
        current = dict(self.capture(), wifi_regulatory={
            'status': 'resolved', 'kernel': {'global_country': 'US'},
            'selected': {key: expected[key] for key in ('country', 'ccode', 'revision', 'source')}})
        with mock.patch.object(self.base, 'capture', return_value=current):
            self.assertFalse(self.engine.preflight(self.package, self.state)['safe_to_trial'])
        self.assertEqual(self.writes, [])
        self.reboot.assert_not_called()
        self.legacy.FLAG.write_text.assert_not_called()

    def test_matching_separate_stock_regulatory_settings_pass_preflight(self):
        expected = {'country': 'CN', 'ccode': 'CN', 'revision': 38,
                    'source': 'stock-wl-country', 'global_country': '00'}
        self.q['stock_regulatory'] = expected
        self.write_json('qualification.json', dict(self.q, stock_regulatory=expected))
        current = dict(self.capture(), wifi_regulatory={
            'status': 'resolved', 'kernel': {'global_country': '00'},
            'selected': {key: expected[key] for key in ('country', 'ccode', 'revision', 'source')}})
        with mock.patch.object(self.base, 'capture', return_value=current):
            self.assertTrue(self.engine.preflight(self.package, self.state)['safe_to_trial'])
        self.assertEqual(self.writes, [])
        self.reboot.assert_not_called()

    def test_manual_recovery_is_failed_even_if_boot_checks_are_complete(self):
        self.start_trial(); self.return_to_stock()
        self.assertEqual(self.engine.report(self.package, self.state, manual_recovery=True), 1)
        result = json.loads((self.root / 'report.json').read_text())
        self.assertEqual(result['status'], 'failed')
        self.assertTrue(result['restoration_verified'])
        self.assertTrue(self.evidence_file('final.log').exists())
        self.assert_originals()

    def test_cleanup_can_resume_after_final_marker_removed_before_rmdir(self):
        self.start_trial(); self.return_to_stock()
        real_rmdir = Path.rmdir
        def interrupted(path):
            if path == self.state:
                raise OSError('simulated final cleanup interruption')
            return real_rmdir(path)
        with mock.patch.object(Path, 'rmdir', side_effect=interrupted, autospec=True), self.assertRaises(OSError):
            self.engine.report(self.package, self.state)
        writes = list(self.writes)
        self.assertFalse(list(self.state.iterdir()))
        self.assertEqual(self.engine.report(self.package, self.state), 0)
        self.assertEqual(self.writes, writes)
        self.assertFalse(self.state.exists())

    def test_partial_environment_setup_restores_both_without_arming_boot(self):
        self.begin()
        real_set = self.legacy.set_environment.side_effect
        def interrupted(values):
            self.environment['k2_diag_load'] = self.updates['k2_diag_load']
            raise OSError('simulated handler setup failure')
        self.legacy.set_environment.side_effect = interrupted
        with self.assertRaises(OSError):
            self.engine.start(self.package, self.state, self.receipt)
        self.legacy.FLAG.write_text.assert_not_called()
        self.reboot.assert_not_called()
        self.legacy.set_environment.side_effect = real_set
        self.assertEqual(self.engine.report(self.package, self.state), 1)
        self.assert_originals()
        self.assertEqual(self.environment, self.original_environment)

    def test_unrelated_environment_or_default_root_change_blocks_recovery_writes(self):
        self.start_trial(); self.return_to_stock()
        before = list(self.writes)
        self.environment['unrelated-setting'] = 'external-fixture-change'
        with self.assertRaisesRegex(ValueError, 'Unrelated boot environment'):
            self.engine.report(self.package, self.state)
        self.assertEqual(self.writes, before)
        self.environment.pop('unrelated-setting')
        with self.files['rootfsA'].open('r+b') as stream:
            stream.write(b'external-root-change')
        with self.assertRaisesRegex(ValueError, 'Original pair'):
            self.engine.report(self.package, self.state)
        self.assertEqual(self.writes, before)
        self.assertTrue((self.state / 'pair-backup/rootfsB.backup').exists())

    def test_missing_stock_service_retains_backups_until_healthy(self):
        self.start_trial(); self.return_to_stock()
        before = list(self.writes)
        with mock.patch.object(self.engine, 'running_process_names', return_value=set()), self.assertRaises(ValueError):
            self.engine.report(self.package, self.state)
        self.assert_originals()
        self.assertGreater(len(self.writes), len(before))
        self.assertTrue((self.state / 'pair-backup/rootfsB.backup').exists())
        self.assertTrue((self.state / 'pair-restore-verified.json').exists())
        after_restore = list(self.writes)
        self.assertEqual(self.engine.report(self.package, self.state), 0)
        self.assertEqual(self.writes, after_restore)
        self.assert_originals()

    def test_corrupt_second_backup_prevents_all_restore_writes(self):
        self.start_trial(); self.return_to_stock()
        (self.state / 'pair-backup/rootfsB.backup').write_bytes(b'corrupted fixture backup')
        before = list(self.writes)
        with self.assertRaises(ValueError):
            self.engine.report(self.package, self.state)
        self.assertEqual(self.writes, before)
        self.assertTrue((self.state / 'pair-backup/bootB.backup').exists())

    def test_wrong_boot_route_evidence_never_requests_payload_write(self):
        self.write_json('pair-route-evidence.json', {'purpose': 'unqualified-route'})
        self.assertFalse(self.engine.preflight(self.package, self.state)['safe_to_trial'])
        self.assertEqual(self.writes, [])
        self.legacy.set_environment.assert_not_called()
        self.reboot.assert_not_called()

    def test_rootfs_a_log_cannot_pass_and_private_logs_are_not_issue_attachments(self):
        self.start_trial(); self.return_to_stock()
        self.logs['final'] = self.logs['final'].replace(b'device 179:7', b'device 179:6')
        self.assertEqual(self.engine.report(self.package, self.state), 1)
        result = json.loads((self.root / 'report.json').read_text())
        self.assertFalse(result['checks']['read_only_rootfsB'])
        self.assertTrue(result['restoration_verified'])
        self.assertTrue(self.evidence_file('final.log').exists())
        with zipfile.ZipFile(self.root / 'issue.zip') as archive:
            self.assertEqual(archive.namelist(), ['report.json'])
        self.assert_originals()

    def test_network_startup_markers_never_claim_authenticated_wifi_ssh(self):
        self.start_trial(); self.return_to_stock()
        self.logs['final'] += (b'minimal-linux-regulatory-qualified\n'
                               b'minimal-linux-association-qualified\n'
                               b'minimal-linux-dhcp-qualified\n'
                               b'minimal-linux-network-qualified\n'
                               b'minimal-linux-ssh-ready\n')
        self.assertEqual(self.engine.report(self.package, self.state), 0)
        result = json.loads((self.root / 'report.json').read_text())
        self.assertEqual(len(result['network_observations']), 5)
        self.assertTrue(all(result['network_observations'].values()))
        self.assertEqual(result['authenticated_wifi_ssh'], 'not independently verified by this report')
        self.assert_originals()

    def test_missing_or_embedded_network_markers_are_not_success_observations(self):
        self.start_trial(); self.return_to_stock()
        self.logs['final'] += b'prefix-minimal-linux-network-qualified-suffix\n'
        self.assertEqual(self.engine.report(self.package, self.state), 0)
        result = json.loads((self.root / 'report.json').read_text())
        self.assertFalse(any(result['network_observations'].values()))
        self.assertEqual(result['authenticated_wifi_ssh'], 'not independently verified by this report')

    def test_cleanup_resumes_after_baseline_and_environment_journals_deleted(self):
        self.start_trial(); self.return_to_stock()
        real_unlink = Path.unlink
        def interrupted(path, *args, **kwargs):
            if path == self.state / 'pair-context.json':
                raise OSError('simulated partial metadata cleanup')
            return real_unlink(path, *args, **kwargs)
        with mock.patch.object(Path, 'unlink', side_effect=interrupted, autospec=True), self.assertRaises(OSError):
            self.engine.report(self.package, self.state)
        self.assertTrue((self.state / 'paired-finished.json').exists())
        before = list(self.writes)
        self.assertEqual(self.engine.report(self.package, self.state), 0)
        self.assertEqual(self.writes, before)
        self.assert_originals()

    def test_incomplete_backup_without_stage_can_be_cleaned_only_after_proof_matches(self):
        self.begin()
        def interrupted(path, *args, **kwargs):
            path.mkdir(mode=0o700)
            self.private_bytes(path / 'bootB.backup', b'incomplete backup fixture')
            raise OSError('simulated backup interruption')
        with mock.patch.object(self.storage, 'backup_pair', side_effect=interrupted), self.assertRaises(OSError):
            self.engine.start(self.package, self.state, self.receipt)
        self.assertEqual(self.writes, [])
        self.assertEqual(self.engine.report(self.package, self.state), 1)
        self.assertFalse(self.state.exists())
        self.assert_originals()

    def test_busy_printer_or_mounted_inactive_root_blocks_before_any_write(self):
        with mock.patch.object(self.legacy, 'idle', side_effect=ValueError('nonzero heater target')):
            self.assertFalse(self.engine.preflight(self.package, self.state)['safe_to_trial'])
        self.assertEqual(self.writes, [])
        self.assertEqual(self.engine.report(self.package, self.state), 1)
        self.state.mkdir(mode=0o700)
        with mock.patch.object(self.storage, 'block_usage', return_value=({'179:6', '179:7'}, set())):
            self.assertFalse(self.engine.preflight(self.package, self.state)['safe_to_trial'])
        self.assertEqual(self.writes, [])
        self.legacy.FLAG.write_text.assert_not_called()

    def test_heater_change_after_staging_prevents_boot_and_can_recover(self):
        self.begin()
        def became_busy(package):
            self.assertEqual(package, self.package)
            if len(self.writes) >= 2:
                raise ValueError('nonzero heater target')
        self.legacy.idle.side_effect = became_busy
        with self.assertRaises(ValueError):
            self.engine.start(self.package, self.state, self.receipt)
        self.legacy.FLAG.write_text.assert_not_called()
        self.reboot.assert_not_called()
        self.legacy.idle.side_effect = None
        self.assertEqual(self.engine.report(self.package, self.state), 1)
        self.assert_originals()

    def test_missing_final_log_still_restores_both_payloads(self):
        self.start_trial(); self.return_to_stock()
        self.logs['final'] = b''
        self.assertEqual(self.engine.report(self.package, self.state), 1)
        result = json.loads((self.root / 'report.json').read_text())
        self.assertEqual(result['status'], 'inconclusive')
        self.assertFalse(result['checks']['final_record'])
        self.assertTrue(result['restoration_verified'])
        self.assert_originals()

    def test_non_utf8_log_is_retained_with_original_bounded_bytes(self):
        self.start_trial(); self.return_to_stock()
        self.logs['final'] += b'\xff' * 400000
        self.assertEqual(self.engine.report(self.package, self.state, manual_recovery=True), 1)
        self.assertEqual(self.evidence_file('final.log').read_bytes(), self.logs['final'])
        self.assert_originals()

    def test_consecutive_failed_trials_retain_distinct_evidence(self):
        originals = []
        for run in range(2):
            if run:
                self.state.mkdir(mode=0o700)
                self.reboot.reset_mock()
            self.logs['final'] += ('run-%d\n' % run).encode()
            originals.append(self.logs['final'])
            self.start_trial(); self.return_to_stock()
            self.assertEqual(self.engine.report(self.package, self.state, manual_recovery=True), 1)
            self.assertFalse(self.state.exists())
            self.assert_originals()
        retained = list((self.root / 'private-evidence').rglob('final.log'))
        self.assertEqual(len(retained), 2)
        self.assertEqual({p.read_bytes() for p in retained}, set(originals))

    def test_pending_assessment_is_discarded_before_restoration_retry(self):
        self.start_trial(); self.return_to_stock()
        self.private_bytes(self.state / '.kernel-test-paired-assessment.json.pending', b'{')
        self.assertEqual(self.engine.report(self.package, self.state), 0)
        self.assert_originals()
        self.assertFalse(self.state.exists())

    def test_interrupted_log_extraction_can_retry_before_restoration(self):
        self.start_trial(); self.return_to_stock()
        publish = self.tx.publish
        def interrupted(folder, name, data):
            if name == 'early.log':
                self.private_bytes(folder / '.kernel-test-early.log.pending', data[:5])
                raise OSError('simulated log extraction interruption')
            return publish(folder, name, data)
        with mock.patch.object(self.tx, 'publish', side_effect=interrupted), self.assertRaises(OSError):
            self.engine.report(self.package, self.state)
        self.assertFalse((self.state / 'early.log').exists())
        self.assertTrue((self.state / 'pair-backup/rootfsB.backup').exists())
        self.assertEqual(self.engine.report(self.package, self.state), 0)
        self.assert_originals()
        self.assertFalse(self.state.exists())

    def test_interrupted_evidence_retry_reuses_the_same_run_directory(self):
        self.start_trial(); self.return_to_stock()
        publish = self.tx.publish
        def interrupted(folder, name, data):
            if name == 'final.log' and folder.parent.name == 'private-evidence':
                self.private_bytes(folder / '.kernel-test-final.log.pending', data[:5])
                raise OSError('simulated evidence interruption')
            return publish(folder, name, data)
        with mock.patch.object(self.tx, 'publish', side_effect=interrupted), self.assertRaises(OSError):
            self.engine.report(self.package, self.state, manual_recovery=True)
        first_id = self.tx.load(self.state, 'evidence-run.json')['id']
        writes = list(self.writes)
        self.assertEqual(self.engine.report(self.package, self.state, manual_recovery=True), 1)
        self.assertEqual(self.writes, writes)
        self.assertEqual(self.evidence_file('final.log').parent.name, first_id)
        self.assertEqual(self.evidence_file('final.log').read_bytes(), self.logs['final'])
        self.assertFalse(list((self.root / 'private-evidence').rglob('*.pending')))
        self.assertFalse(self.state.exists())

    def test_usb_role_check_refuses_device_mode_and_any_attached_gadget(self):
        role = self.engine.USB_ROLE
        state = Path('/synthetic-udc/state')
        for mode, attachment, valid in (('usb_host', 'not attached', True),
                                        ('usb_device', 'not attached', False),
                                        ('usb_host', 'configured', False),
                                        ('usb_host', 'powered', False)):
            values = {role: mode, state: attachment}
            with self.subTest(mode=mode, attachment=attachment):
                if valid:
                    self.real_usb_check(read=values.__getitem__, paths=lambda: [state])
                else:
                    with self.assertRaises(ValueError):
                        self.real_usb_check(read=values.__getitem__, paths=lambda: [state])

    def test_device_role_blocks_preflight_and_is_never_automatically_changed(self):
        with mock.patch.object(self.engine, 'check_usb_host_role', side_effect=ValueError('USB0 device mode')):
            self.assertFalse(self.engine.preflight(self.package, self.state)['safe_to_trial'])
        self.assertEqual(self.writes, [])
        self.legacy.set_environment.assert_not_called()
        self.legacy.FLAG.write_text.assert_not_called()

    def test_observed_root_cannot_be_inferred_from_a_matching_persisted_template(self):
        path = self.root / 'pair-route-evidence.json'
        evidence = json.loads(path.read_text())
        evidence['observed_stock_root'] = '/dev/mmcblk0p7'
        self.write_json(path.name, evidence)
        route = json.loads((self.root / 'pair-route.json').read_text())
        route['evidence_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        self.write_json('pair-route.json', route)
        self.assertFalse(self.engine.preflight(self.package, self.state)['safe_to_trial'])
        self.assertEqual(self.writes, [])
        self.legacy.set_environment.assert_not_called()
