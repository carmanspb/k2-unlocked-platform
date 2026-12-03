# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Bind a stock-only paired restoration proof to the current preflight sample.

This is a prerequisite for a paired trial, not proof that a new rootfs will
boot or return automatically. It performs no device I/O or boot requests.
"""
import re


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify(proof, sample, mac_address, boot_environment_sha256, transaction_source_sha256):
    require(proof.get('schema') == 1 and proof.get('qualified') is True and
            proof.get('purpose') == 'stock-paired-recovery-control',
            'A completed stock-only paired restoration proof is required')
    require(sample.get('normal_slot') == 'A', 'Paired recovery currently qualifies only A-default Plus')
    require(isinstance(sample.get('serial_number'), str) and re.fullmatch('[0-9A-Fa-f]{14}', sample['serial_number']) and
            isinstance(sample.get('layout_sha256'), str) and re.fullmatch('[0-9a-f]{64}', sample['layout_sha256']),
            'Paired restoration proof requires a valid printer identity and layout fingerprint')
    for key in ('normal_slot', 'serial_number', 'layout_sha256', 'payload_sha256'):
        require(proof.get(key) == sample.get(key) and sample.get(key) is not None,
                'Paired restoration proof differs from current printer: ' + key)
    hashes = sample['payload_sha256']
    require(isinstance(hashes, dict) and set(hashes) == {'bootA', 'bootB', 'rootfsA', 'rootfsB'} and
            all(isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) for value in hashes.values()),
            'Paired restoration proof requires all four current payload hashes')
    require(isinstance(mac_address, str) and re.fullmatch('(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', mac_address) and
            proof.get('mac_address') == mac_address, 'Paired restoration proof belongs to a different wireless identity')
    require(isinstance(boot_environment_sha256, dict) and set(boot_environment_sha256) == {'env', 'env-redund'} and
            all(isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) for value in boot_environment_sha256.values()) and
            proof.get('boot_environment_sha256') == boot_environment_sha256,
            'Boot environment differs from the paired restoration control')
    require(isinstance(transaction_source_sha256, str) and re.fullmatch('[0-9a-f]{64}', transaction_source_sha256) and
            proof.get('transaction_source_sha256') == transaction_source_sha256,
            'Paired restoration implementation differs from its hardware control')
