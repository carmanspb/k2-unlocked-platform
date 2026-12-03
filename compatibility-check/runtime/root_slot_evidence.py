# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Reserve and collect evidence in the verified inactive root partition."""
import os
import struct
import zlib

import pair_storage as storage
import pair_transaction as transaction

PAGE = 4096
WINDOW = 512 * 1024
RECORD = 136 * 1024
LIMIT = 132 * 1024
JOURNAL = 'root-slot-evidence.json'
FILES = ('shared-checkpoint.log', 'shared-device-tree.log', 'shared-trial.log')


def reserve(state, normal, candidate):
    target = storage.pair(normal)[1]
    minor, size = storage.PAYLOADS[target]
    offset = size - WINDOW
    storage.require(0 < candidate['size'] <= offset, 'Test filesystem overlaps the evidence area')
    nonce = os.urandom(16)
    guard = struct.pack('<12sB3x16s', b'K2ROOTLOGv1', minor, nonce).ljust(WINDOW, b'\0')
    transaction.save(state, JOURNAL, {'target': target, 'nonce': nonce.hex()})
    with os.fdopen(storage.block_open(target, normal_slot=normal), 'rb+') as device:
        storage.require(os.pwrite(device.fileno(), guard, offset) == len(guard),
                        'Could not reserve the test slot evidence area')
        os.fsync(device.fileno())
        storage.require(os.pread(device.fileno(), WINDOW, offset) == guard,
                        'Test slot evidence reservation readback failed')


def collect(state, normal):
    try:
        journal = transaction.load(state, JOURNAL)
    except FileNotFoundError:
        return
    target = storage.pair(normal)[1]
    minor, size = storage.PAYLOADS[target]
    nonce = bytes.fromhex(journal['nonce'])
    storage.require(journal['target'] == target and len(nonce) == 16, 'Invalid evidence reservation journal')
    offset = size - WINDOW
    with os.fdopen(storage.block_open(target), 'rb') as device:
        fd = device.fileno()
        guard = struct.pack('<12sB3x16s', b'K2ROOTLOGv1', minor, nonce)
        # After an interrupted report the slot may already have been restored.
        # Keep any checkpoints previously copied to the private working folder.
        if os.pread(fd, len(guard), offset) != guard:
            return
        for index, name in enumerate(FILES):
            if (state / name).exists() or (state / name).is_symlink():
                continue
            start = offset + PAGE + index * RECORD
            header = os.pread(fd, 40, start)
            if len(header) != 40:
                continue
            magic, written_nonce, length, checksum = struct.unpack('<16s16sII', header)
            if magic.rstrip(b'\0') != b'K2ROOTRECv1' or written_nonce != nonce or not 0 < length <= LIMIT:
                continue
            payload = os.pread(fd, length, start + PAGE)
            if len(payload) == length and zlib.crc32(payload) == checksum:
                transaction.publish(state, name, payload)
