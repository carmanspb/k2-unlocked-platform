# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Interrupted pair staging/restoration with disposable files, never block nodes."""
import hashlib
import contextlib
import importlib.util
import json
import os
import runpy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]


def load(name, filename):
    directories = [ROOT / path for path in ('shared', 'platform/diagnostics', 'compatibility-check/runtime')]
    source = next(directory / filename for directory in directories if (directory / filename).is_file())
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, 'path', [*map(str, directories), *sys.path]):
        spec.loader.exec_module(module)
    return module


class PairFixture:
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.state = self.root / 'state'
        self.state.mkdir(mode=0o700)
        self.storage = load('transaction_storage', 'pair_storage.py')
        with mock.patch.dict(sys.modules, pair_storage=self.storage):
            self.tx = load('pair_transaction_test', 'pair_transaction.py')
        self.normal = 'A'
        self.files, self.original, self.writes = {}, {}, []
        payloads = {name: (minor, self.storage.CHUNK * (2 if name.startswith('boot') else 4))
                    for name, (minor, size) in self.storage.PAYLOADS.items()}
        patch = mock.patch.object(self.storage, 'PAYLOADS', payloads)
        patch.start()
        self.addCleanup(patch.stop)
        for index, (name, (_, size)) in enumerate(payloads.items()):
            self.original[name] = bytes([index + 10]) * size
            self.files[name] = self.root / name
            self.files[name].write_bytes(self.original[name])
            self.files[name].chmod(0o600)
        def open_payload(name, normal_slot=None):
            if normal_slot is not None:
                self.assertIn(name, self.storage.pair(normal_slot))
                self.writes.append(name)
            return os.open(self.files[name], os.O_RDONLY if normal_slot is None else os.O_RDWR)
        patch = mock.patch.object(self.storage, 'block_open', side_effect=open_payload)
        patch.start()
        self.addCleanup(patch.stop)

    def guard(self, *, names=None):
        return {'normal_slot': self.normal, 'serial_number': '00000000000001',
                'layout_sha256': '0' * 64, 'payload_sha256': self.tx.inventory_hashes() if names is None else self.tx.inventory_hashes(names=names)}

    def candidates(self):
        result = {}
        for name in self.storage.pair(self.normal):
            size = self.storage.PAYLOADS[name][1] if name.startswith('boot') else self.storage.CHUNK + 19
            path = self.root / (name + '.candidate')
            path.write_bytes(b'c' * size)
            path.chmod(0o600)
            result[name] = {'path': path, 'size': size, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        return result

    def assert_originals(self):
        for name in self.original:
            self.assertEqual(self.files[name].read_bytes(), self.original[name], name)

    def run_cycle(self):
        self.tx.prepare(self.state, self.guard)
        candidates = self.candidates()
        self.tx.stage(self.state, self.guard, candidates)
        self.assertTrue((self.state / 'pair-stage-verified.json').is_file())
        for name, candidate in candidates.items():
            staged = self.files[name].read_bytes()
            self.assertEqual(staged[:candidate['size']], candidate['path'].read_bytes())
            self.assertEqual(staged[candidate['size']:], self.original[name][candidate['size']:])
        self.tx.restore(self.state, self.guard)
        self.assert_originals()
        self.assertTrue((self.state / 'pair-backup/verified.json').is_file())
        self.assertTrue((self.state / 'pair-restore-verified.json').is_file())
        self.assertEqual(set(self.writes), set(self.storage.pair(self.normal)))
        before = list(self.writes)
        self.tx.restore(self.state, self.guard)
        self.assertEqual(self.writes, before, 'Already verified restoration must not rewrite the pair')
        self.assertNotIn(str(self.root), (self.state / 'pair-stage-intent.json').read_text())



class PairTransaction(PairFixture, unittest.TestCase):
    def test_change_during_combined_backup_blocks_both_writes(self):
        self.tx.prepare(self.state, self.guard, initial=self.guard(), immediate_stage=True)
        with self.files['rootfsB'].open('r+b') as stream:
            stream.write(b'x')
        with self.assertRaisesRegex(ValueError, 'Payload changed before staging'):
            self.tx.stage(self.state, self.guard, self.candidates(), selected_guard=self.guard)
        self.assertEqual(self.writes, [])
        self.assertFalse((self.state / 'pair-stage-intent.json').exists())
        self.assertTrue((self.state / 'pair-backup/verified.json').is_file())

    def test_untouched_rootfs_change_stops_second_write(self):
        self.tx.prepare(self.state, self.guard)
        def changed(**kwargs):
            with self.files['rootfsB'].open('r+b') as stream:
                stream.write(b'x')
            return self.guard(**kwargs)
        with self.assertRaisesRegex(ValueError, 'Protected or untouched'):
            self.tx.stage(self.state, self.guard, self.candidates(), selected_guard=changed)
        self.assertEqual(self.writes, ['bootB'])
        self.assertFalse((self.state / 'pair-stage-verified.json').exists())

    def test_active_rootfs_change_blocks_boot_after_readback(self):
        self.tx.prepare(self.state, self.guard)
        def changed(**kwargs):
            if len(self.writes) == 2:
                with self.files['rootfsA'].open('r+b') as stream:
                    stream.write(b'x')
            return self.guard(**kwargs)
        with self.assertRaisesRegex(ValueError, 'Protected or untouched'):
            self.tx.stage(self.state, self.guard, self.candidates(), selected_guard=changed)
        self.assertEqual(self.writes, ['bootB', 'rootfsB'])
        self.assertFalse((self.state / 'pair-stage-verified.json').exists())

    def test_missing_selected_hash_blocks_staging(self):
        self.tx.prepare(self.state, self.guard)
        def incomplete(**kwargs):
            sample = self.guard(**kwargs)
            del sample['payload_sha256']['bootA']
            return sample
        with self.assertRaisesRegex(ValueError, 'Protected or untouched'):
            self.tx.stage(self.state, self.guard, self.candidates(), selected_guard=incomplete)
        self.assertEqual(self.writes, ['bootB'])

    def test_restage_retains_the_first_backup_for_normal_recovery(self):
        self.tx.prepare(self.state, self.guard)
        candidates = self.candidates()
        self.tx.stage(self.state, self.guard, candidates)
        baseline = self.guard()
        backups = {name: (self.state / 'pair-backup' / (name + '.backup')).read_bytes()
                   for name in candidates}
        (self.state / 'pair-stage-verified.json').unlink()
        for name, candidate in candidates.items():
            (self.state / ('pair-write-' + name + '.json')).unlink()
            data = b'd' * candidate['size']
            candidate['path'].write_bytes(data)
            candidate['sha256'] = hashlib.sha256(data).hexdigest()

        self.tx.stage(self.state, self.guard, candidates, staged_baseline=baseline)
        for name, candidate in candidates.items():
            self.assertEqual(self.files[name].read_bytes()[:candidate['size']], candidate['path'].read_bytes())
            self.assertEqual((self.state / 'pair-backup' / (name + '.backup')).read_bytes(), backups[name])
        # Trial evidence changes the tail beyond the staged SquashFS prefix.
        root = next(name for name in candidates if name.startswith('rootfs'))
        with self.files[root].open('rb+') as device:
            device.seek(-len(b'trial evidence'), os.SEEK_END)
            device.write(b'trial evidence')
        self.tx.restore(self.state, self.guard)
        self.assert_originals()

    def test_interrupted_journal_write_does_not_publish_partial_json(self):
        real_fdopen = os.fdopen
        @contextlib.contextmanager
        def interrupted(descriptor, mode):
            with real_fdopen(descriptor, mode) as stream:
                class PartialWriter:
                    def write(self, data):
                        stream.write(data[:1])
                        stream.flush()
                        raise OSError('simulated interrupted journal write')
                yield PartialWriter()
        with mock.patch.object(self.tx.os, 'fdopen', side_effect=interrupted), self.assertRaises(OSError):
            self.tx.save(self.state, 'paired-assessment.json', {'checks': {'complete': True}})
        self.assertFalse((self.state / 'paired-assessment.json').exists())
        self.tx.save(self.state, 'paired-assessment.json', {'checks': {'complete': True}})
        self.assertEqual(self.tx.load(self.state, 'paired-assessment.json'), {'checks': {'complete': True}})

    def test_atomic_journal_preserves_existing_final_and_refuses_unsafe_pending(self):
        self.tx.save(self.state, 'existing.json', {'original': True})
        with self.assertRaises(FileExistsError):
            self.tx.save(self.state, 'existing.json', {'replacement': True})
        self.assertEqual(self.tx.load(self.state, 'existing.json'), {'original': True})
        other = self.root / 'unrelated'
        other.write_bytes(b'preserve')
        (self.state / '.kernel-test-assessment.json.pending').symlink_to(other)
        with self.assertRaises(ValueError):
            self.tx.save(self.state, 'assessment.json', {'complete': True})
        self.assertEqual(other.read_bytes(), b'preserve')
        self.assertFalse((self.state / 'assessment.json').exists())

    def test_complete_cycle_preserves_default_a_and_original_tail(self):
        self.run_cycle()

    def test_complete_cycle_discovers_a_when_default_is_b(self):
        self.normal = 'B'
        self.run_cycle()

    def verify_shared_report(self, rtc, shared, model, release, reconcile, environment, original):
        rtc['value'] = '0x0'
        root = '7' if self.normal == 'A' else '6'
        panel = 'gc9503cv_ue_480_800' if model == 'k2-plus' else 'nv3049_mipi_tjc39_480_800'
        resolution = '1080p' if model == 'k2-plus' else '720p'
        radio = 'ap6256' if model == 'k2-plus' else 'aic8800dc'
        self.tx.publish(self.state, 'shared-trial.log',
                        (f'k2-panel-enabled={panel}\ntouchscreen=found\nphysical-touch-targets-result 5/5\nphysical-touch-targets-passed\n'
                         f'K2 compatibility check booted\nmodel={model}\nkernel={release}\n'
                         f'root=/dev/mmcblk0p{root}\nscreen-readback-valid=1\nudisk=mounted-read-only\n'
                         f'wifi-radio={radio}\nwifi-check=registered-down\n'
                         f'chamber-usb=1d6c:0103 rev=0200 mode=h264-{resolution}15\n'
                         f'uvc-capture-summary 30 frames 0 errors 2100 ms\nuvc-{resolution}-repeated-capture-passed\n'
                         '--- kernel log ---\nCompatibility startup checks completed.\n').encode())

        def verify():
            self.assert_originals()
            return environment == original

        result = shared.report(self.state, self.guard, reconcile, verify)
        self.assertEqual(result['status'], 'passed')
        shared.discard_restored_backups(self.state, self.guard)
        self.assertFalse((self.state / 'pair-backup').exists())
        before = list(self.writes)
        self.assertEqual(shared.report(self.state, self.guard, reconcile, verify), result)
        self.assertEqual(self.writes, before)
        self.assertEqual(set(self.writes), set(self.storage.pair(self.normal)))

    def start_and_check_reads(self, shared, candidates, model, release, arm, panel):
        with mock.patch.object(self.tx, 'inventory_hashes', wraps=self.tx.inventory_hashes) as scans:
            shared.start(self.state, self.guard, candidates, model, release, arm, panel=panel,
                         selected_guard=self.guard)
        active = {'boot' + self.normal, 'rootfs' + self.normal}
        pending = active | {self.storage.pair(self.normal)[1]}
        self.assertEqual([set(call.kwargs.get('names', self.storage.PAYLOADS)) for call in scans.call_args_list],
                         [set(self.storage.PAYLOADS), set(self.storage.PAYLOADS), pending, active])

    def shared_cycle(self, model):
        with mock.patch.dict(sys.modules, pair_storage=self.storage, pair_transaction=self.tx):
            shared = load('shared_transaction_integration', 'shared_transaction.py')
        boot = runpy.run_path(str(ROOT / 'platform/update/boot-selection'))
        template = (ROOT / 'compatibility-check/runtime/stock-boot-template').read_text().strip()
        original = {'bootcmd': boot['BOOT_COMMAND'], 'boot_normal': boot['NORMAL_ROUTE'],
                    'boot_partition': 'boot' + self.normal, 'root_partition': 'rootfs' + self.normal,
                    'boot_fastboot': 'fastboot', 'setargs_nand': template}
        environment = original.copy()
        flag = mock.Mock()
        rtc = {'value': '0x0'}
        flag.read_text.side_effect = lambda: rtc['value']
        flag.write_text.side_effect = lambda value: rtc.update(value='0x5f')

        def command(args):
            if args[0] == boot['FW_PRINTENV']:
                return '\n'.join(f'{key}={value}' for key, value in environment.items())
            self.assertEqual(args[0], boot['FW_SETENV'])
            for line in Path(args[-1]).read_text().splitlines():
                name, value = line.split(' ', 1)
                self.assertEqual(name, 'boot_fastboot')
                environment[name] = value

        options = {'command': command, 'runtime': str(self.root), 'flag': flag}
        candidates = self.candidates()
        release = '6.18.66-k2unlocked-0.1.0'

        def arm(slot, mode):
            self.assertTrue((self.state / 'pair-stage-verified.json').exists())
            for name, item in candidates.items():
                self.assertEqual(self.files[name].read_bytes()[:item['size']], item['path'].read_bytes())
            boot['arm_one_shot'](slot, mode, template, lambda intent: self.tx.save(
                self.state, 'boot-intent.json', intent), **options)

        def reconcile(slot, mode):
            intent = self.tx.load(self.state, 'boot-intent.json')
            self.assertEqual((intent['slot'], intent['mode']), (slot, mode))
            boot['restore_one_shot'](intent, template, **options)

        panel = 'gc9503cv_ue_480_800' if model == 'k2-plus' else 'nv3049_mipi_tjc39_480_800'
        self.start_and_check_reads(shared, candidates, model, release, arm, panel)
        self.assertEqual(boot['selected'](environment), self.normal)
        self.assertEqual(rtc['value'], '0x5f')
        with self.assertRaisesRegex(ValueError, 'still active'):
            shared.report(self.state, self.guard, reconcile, lambda: False)
        self.assertTrue((self.state / 'pair-backup/verified.json').exists())
        self.verify_shared_report(rtc, shared, model, release, reconcile, environment, original)

    def test_shared_trial_from_a_to_b_and_back(self):
        self.shared_cycle('k2-plus')

    def test_shared_trial_from_b_to_a_and_back(self):
        self.normal = 'B'
        self.shared_cycle('k2-pro')

    def test_base_trial_from_a_to_b_and_back(self):
        self.shared_cycle('k2')

    def test_base_trial_from_b_to_a_and_back(self):
        self.normal = 'B'
        self.shared_cycle('k2')

    def fail_second_chunk(self, name):
        original_write = os.pwrite
        inode = self.files[name].stat().st_ino
        def write(descriptor, data, offset):
            if os.fstat(descriptor).st_ino == inode and offset >= self.storage.CHUNK:
                raise OSError('Simulated power loss during rootfs write')
            return original_write(descriptor, data, offset)
        return mock.patch.object(self.tx.os, 'pwrite', side_effect=write)

    def test_interrupted_rootfs_stage_restores_both_and_retains_backups(self):
        self.tx.prepare(self.state, self.guard)
        with self.fail_second_chunk('rootfsB'), self.assertRaises(OSError):
            self.tx.stage(self.state, self.guard, self.candidates())
        self.assertFalse((self.state / 'pair-stage-verified.json').exists())
        self.assertTrue((self.state / 'pair-write-rootfsB.json').is_file())
        with self.assertRaises(ValueError):
            self.tx.stage(self.state, self.guard, self.candidates())
        self.tx.restore(self.state, self.guard)
        self.assert_originals()
        self.assertTrue((self.state / 'pair-backup/rootfsB.backup').exists())

    def test_report_recovery_checks_layout_before_writes_and_scans_slots_once(self):
        self.tx.prepare(self.state, self.guard)
        self.tx.stage(self.state, self.guard, self.candidates())
        layout, _ = self.tx.protected(self.guard())
        check_layout = mock.Mock(return_value=layout)
        with mock.patch.object(self.tx, 'inventory_hashes', wraps=self.tx.inventory_hashes) as inventory:
            self.tx.restore(self.state, self.guard, check_layout=check_layout)
        inventory.assert_called_once_with()
        self.assertEqual(check_layout.call_count, 3)
        self.assert_originals()

    def test_interrupted_restore_can_be_retried_from_the_same_backups(self):
        self.tx.prepare(self.state, self.guard)
        self.tx.stage(self.state, self.guard, self.candidates())
        with self.fail_second_chunk('rootfsB'), self.assertRaises(OSError):
            self.tx.restore(self.state, self.guard)
        self.assertFalse((self.state / 'pair-restore-verified.json').exists())
        self.assertTrue((self.state / 'pair-restore-intent.json').exists())
        self.tx.restore(self.state, self.guard)
        self.assert_originals()

    def test_corrupt_second_backup_blocks_all_restore_writes(self):
        self.tx.prepare(self.state, self.guard)
        self.tx.stage(self.state, self.guard, self.candidates())
        (self.state / 'pair-backup/rootfsB.backup').write_bytes(b'corrupt')
        self.writes.clear()
        with self.assertRaises(ValueError):
            self.tx.restore(self.state, self.guard)
        self.assertEqual(self.writes, [])
        self.assertFalse((self.state / 'pair-restore-intent.json').exists())
        self.assertTrue((self.state / 'pair-backup/bootB.backup').exists())

    def test_guard_change_between_writes_stops_before_second_target(self):
        self.tx.prepare(self.state, self.guard)
        def guarded():
            if self.writes:
                raise ValueError('Inactive rootfs mounted or heater target became nonzero')
            return self.guard()
        with self.assertRaisesRegex(ValueError, 'mounted or heater'):
            self.tx.stage(self.state, guarded, self.candidates())
        self.assertEqual(self.writes, ['bootB'])
        self.assertEqual(self.files['rootfsB'].read_bytes(), self.original['rootfsB'])
        self.tx.restore(self.state, self.guard)
        self.assert_originals()

    def test_changed_identity_or_original_root_blocks_staging_or_recovery(self):
        self.tx.prepare(self.state, self.guard)
        with self.assertRaises(ValueError):
            self.tx.stage(self.state, lambda: dict(self.guard(), serial_number='00000000000002'), self.candidates())
        self.assertEqual(self.writes, [])
        self.tx.stage(self.state, self.guard, self.candidates())
        self.files['rootfsA'].write_bytes(b'changed by an external fixture actor')
        self.writes.clear()
        with self.assertRaises(ValueError):
            self.tx.restore(self.state, self.guard)
        self.assertEqual(self.writes, [])
        self.assertTrue((self.state / 'pair-backup/rootfsB.backup').exists())

    def test_late_inactive_change_prevents_verified_restore_marker(self):
        self.tx.prepare(self.state, self.guard)
        self.tx.stage(self.state, self.guard, self.candidates())
        changed = []
        def interfered():
            if len(self.writes) == 4 and not changed:
                with self.files['rootfsB'].open('r+b') as stream:
                    stream.write(b'x')
                changed.append(True)
            return self.guard()
        with self.assertRaisesRegex(ValueError, 'Payload changed'):
            self.tx.restore(self.state, interfered)
        self.assertFalse((self.state / 'pair-restore-verified.json').exists())
        self.assertTrue((self.state / 'pair-backup/rootfsB.backup').exists())
        self.tx.restore(self.state, self.guard)
        self.assert_originals()

    def test_inactive_change_after_backup_blocks_staging_without_write_intent(self):
        self.tx.prepare(self.state, self.guard)
        self.files['rootfsB'].write_bytes(b'x' * self.storage.PAYLOADS['rootfsB'][1])
        with self.assertRaisesRegex(ValueError, 'Payload changed before staging'):
            self.tx.stage(self.state, self.guard, self.candidates())
        self.assertEqual(self.writes, [])
        self.assertFalse((self.state / 'pair-stage-intent.json').exists())

    def test_second_candidate_checksum_failure_prevents_first_device_write(self):
        self.tx.prepare(self.state, self.guard)
        candidates = self.candidates()
        candidates['rootfsB']['sha256'] = 'f' * 64
        with self.assertRaises(ValueError):
            self.tx.stage(self.state, self.guard, candidates)
        self.assertEqual(self.writes, [])
        self.assertFalse((self.state / 'pair-stage-intent.json').exists())
        self.assert_originals()
