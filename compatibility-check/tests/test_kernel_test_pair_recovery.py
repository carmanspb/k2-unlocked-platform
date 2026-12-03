# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Recovery qualification is printer-, layout-, payload- and implementation-bound."""
import copy
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('pair_recovery', ROOT / 'platform/diagnostics/pair_recovery.py')
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)


class PairedRecovery(unittest.TestCase):
    def setUp(self):
        self.sample = {'normal_slot': 'A', 'serial_number': '00000000000001', 'layout_sha256': 'a' * 64,
                       'payload_sha256': {name: str(index) * 64 for index, name in
                                          enumerate(('bootA', 'bootB', 'rootfsA', 'rootfsB'), 1)}}
        self.mac = '02:00:00:00:00:01'
        self.env = {'env': 'b' * 64, 'env-redund': 'c' * 64}
        self.source = 'd' * 64
        self.proof = dict(copy.deepcopy(self.sample), schema=1, qualified=True,
                          purpose='stock-paired-recovery-control', mac_address=self.mac,
                          boot_environment_sha256=self.env, transaction_source_sha256=self.source)

    def verify(self, proof=None, sample=None):
        recovery.verify(self.proof if proof is None else proof, self.sample if sample is None else sample,
                        self.mac, self.env, self.source)

    def test_completed_matching_control_is_accepted(self):
        self.verify()

    def test_kernel_only_failed_or_different_printer_proof_is_rejected(self):
        for key, value in (('purpose', 'kernel-only'), ('qualified', False), ('qualified', 1),
                           ('serial_number', '00000000000002'), ('layout_sha256', 'e' * 64),
                           ('normal_slot', 'B'), ('mac_address', '02:00:00:00:00:02'),
                           ('transaction_source_sha256', 'f' * 64), ('boot_environment_sha256', {})):
            proof = dict(self.proof, **{key: value})
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                self.verify(proof=proof)

    def test_any_payload_change_after_control_requires_requalification(self):
        for name in self.sample['payload_sha256']:
            current = copy.deepcopy(self.sample)
            current['payload_sha256'][name] = 'f' * 64
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.verify(sample=current)
        current = copy.deepcopy(self.sample)
        current['payload_sha256'].pop('rootfsB')
        proof = dict(self.proof, payload_sha256=current['payload_sha256'])
        with self.assertRaises(ValueError):
            self.verify(proof=proof, sample=current)

    def test_matching_b_default_or_missing_identity_cannot_extend_hardware_scope(self):
        for key, value in (('normal_slot', 'B'), ('serial_number', ''), ('layout_sha256', None)):
            sample = dict(self.sample, **{key: value})
            proof = dict(self.proof, **{key: value})
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify(proof=proof, sample=sample)
