#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Prepare or recover a diagnostic B-tail log in local image files only."""
import argparse
import os
from pathlib import Path
import stat
import struct
import zlib

SLOT_SIZE = 16 * 1024 * 1024
OFFSET = 14 * 1024 * 1024
WINDOW = SLOT_SIZE - OFFSET
PAGE = 4096
CAPACITY = WINDOW - 2 * PAGE
GUARD_MAGIC = b'K2SLOTLOGv1'.ljust(16, b'\0')
RECORD_MAGIC = b'K2LOGRECORDv1'.ljust(16, b'\0')


def local_image(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != SLOT_SIZE:
            raise ValueError('Expected a single-link, 16 MiB local regular file')
        with os.fdopen(fd, 'rb', closefd=False) as source:
            return source.read()
    finally:
        os.close(fd)


def check_layout(data):
    if len(data) != SLOT_SIZE or data[:8] != b'ANDROID!':
        raise ValueError('Expected a 16 MiB Android kernel image')
    kernel, _, ramdisk, _, second, _, _, page, version, _ = struct.unpack_from('<10I', data, 8)
    dtbo_size, dtbo_offset, header_size, dtb_size, _ = struct.unpack_from('<IQIIQ', data, 1632)
    if page != 2048 or version != 2 or header_size != 1660:
        raise ValueError('Unsupported Android boot header')
    if not kernel or ramdisk or second or dtbo_size or dtbo_offset or not dtb_size:
        raise ValueError('Expected a kernel and separate DTB, without external ramdisk/DTBO')
    tree_offset = page + (kernel + page - 1) // page * page
    end = tree_offset + (dtb_size + page - 1) // page * page
    if end > OFFSET or data[tree_offset:tree_offset + 4] != b'\xd0\x0d\xfe\xed':
        raise ValueError('Boot payload overlaps the reserved log window or has no FDT')
    if struct.unpack_from('>I', data, tree_offset + 4)[0] != dtb_size:
        raise ValueError('Bootloader FDT size differs from the header')


def arm(data, journal=False):
    check_layout(data)
    if any(data[OFFSET:]):
        raise ValueError('Reserved B-tail window is not entirely zero')
    prefix = data[:OFFSET]
    guard = bytearray(PAGE)
    guard[:16] = b'K2SLOTLOGv2'.ljust(16, b'\0') if journal else GUARD_MAGIC
    struct.pack_into('<4I', guard, 16, SLOT_SIZE, OFFSET, WINDOW, zlib.crc32(prefix))
    struct.pack_into('<I', guard, 32, zlib.crc32(guard[:32]))
    return prefix + guard + data[OFFSET + PAGE:]


def validate_guard(data):
    check_layout(data)
    guard = data[OFFSET:OFFSET + PAGE]
    if guard[:16] not in (GUARD_MAGIC, b'K2SLOTLOGv2'.ljust(16, b'\0')) or any(guard[36:]):
        raise ValueError('Missing or malformed B-tail marker')
    size, offset, window, checksum = struct.unpack_from('<4I', guard, 16)
    if (size, offset, window) != (SLOT_SIZE, OFFSET, WINDOW):
        raise ValueError('B-tail geometry mismatch')
    if zlib.crc32(guard[:32]) != struct.unpack_from('<I', guard, 32)[0]:
        raise ValueError('B-tail marker checksum mismatch')
    prefix = data[:OFFSET]
    if zlib.crc32(prefix) != checksum:
        raise ValueError('Kernel image prefix changed')
    return checksum


def recover_record(data, final=False):
    checksum = validate_guard(data)
    journal = data[OFFSET:OFFSET + 16] == b'K2SLOTLOGv2'.ljust(16, b'\0')
    if final and not journal:
        raise ValueError('Final record requires journal v2')
    start = OFFSET + WINDOW // 2 if final else OFFSET + PAGE
    end = (OFFSET + WINDOW // 2 if journal and not final else SLOT_SIZE)
    frame = data[start:start + PAGE]
    if frame[:16] != RECORD_MAGIC or any(frame[32:]):
        raise ValueError('No complete B-tail log record')
    length, payload_crc, prefix_crc, frame_crc = struct.unpack_from('<4I', frame, 16)
    if not 0 < length <= end - start - PAGE or prefix_crc != checksum or zlib.crc32(frame[:28]) != frame_crc:
        raise ValueError('Invalid B-tail record header')
    payload = data[start + PAGE:start + PAGE + length]
    if zlib.crc32(payload) != payload_crc or any(data[start + PAGE + length:end]):
        raise ValueError('Incomplete or corrupt B-tail payload')
    return payload


def recover(data):
    return recover_record(data)


def save_new(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('prepare', 'extract'))
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        data = local_image(args.image)
        result = arm(data) if args.operation == 'prepare' else recover(data)
        save_new(args.output, result)
        print('Local file created; no printer accessed.')
    except (OSError, ValueError, struct.error) as error:
        parser.exit(1, f'B-tail log operation failed: {error}\n')
