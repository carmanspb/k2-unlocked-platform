# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Bounded-memory private backups for the inactive kernel/rootfs pair.

This module never installs an image or changes boot selection. Its write
handles are restricted to an explicitly bound inactive payload pair. A caller
must separately qualify the board, layout and recovery route.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys

CHUNK = 128 * 1024
PAYLOADS = {'bootA': (4, 16 * 1024 * 1024), 'bootB': (5, 16 * 1024 * 1024),
            'rootfsA': (6, 300 * 1024 * 1024), 'rootfsB': (7, 300 * 1024 * 1024)}


def require(value, message):
    if not value:
        raise ValueError(message)


def pair(normal_slot):
    require(normal_slot in ('A', 'B'), 'Unknown normal slot')
    inactive = 'B' if normal_slot == 'A' else 'A'
    return ('boot' + inactive, 'rootfs' + inactive)


def block_usage(stock):
    """Bounded mount/holder inventory; refuse unqualified persistent swap."""
    mounts = stock.read('/proc/self/mountinfo', 128 * 1024).splitlines()
    require(bool(mounts), 'Mount inventory is empty')
    devices = set()
    for row in mounts:
        fields = row.split()
        require(len(fields) >= 10 and '-' in fields[6:] and
                re.fullmatch(r'[0-9]+:[0-9]+', fields[2]), 'Malformed mount inventory')
        devices.add(fields[2])
    require('179:0' not in devices, 'Whole eMMC disk is mounted')
    swaps = stock.read('/proc/swaps', 128 * 1024).splitlines()
    require(swaps and swaps[0].split() == ['Filename', 'Type', 'Size', 'Used', 'Priority'],
            'Malformed swap inventory')
    for row in swaps[1:]:
        fields = row.split()
        require(len(fields) == 5 and re.fullmatch(r'/dev/zram[0-9]+', fields[0]) and fields[1] == 'partition',
                'Persistent or unknown swap is active')
    require(not stock.paths('/sys/class/block/mmcblk0/holders/*'), 'Whole eMMC disk is held')
    holders = {entry.parent.parent.name for entry in stock.paths('/sys/class/block/mmcblk0p*/holders/*')}
    return devices, holders


def validate_partition_map(observed):
    labels, ranges, device_numbers = {}, [], set()
    for name, fields in observed.items():
        require(re.fullmatch(r'mmcblk0p[1-9][0-9]*', name), 'Invalid partition inventory')
        require(all(isinstance(fields.get(key), str) and fields[key].isdigit()
                    for key in ('partition', 'start', 'size')), 'Invalid geometry')
        number, start, sectors = (int(fields[key]) for key in ('partition', 'start', 'size'))
        require(number > 0 and start > 0 and sectors > 0 and name == 'mmcblk0p' + str(number),
                'Invalid partition bounds')
        device = fields.get('dev')
        require(isinstance(device, str) and re.fullmatch(r'[1-9][0-9]*:[0-9]+', device) and
                device not in device_numbers, 'Missing or duplicate partition device number')
        device_numbers.add(device)
        label = fields.get('label')
        require(isinstance(label, str) and label not in labels, 'Duplicate factory label')
        labels[label] = name
        ranges.append((start, start + sectors))
    ranges.sort()
    require(all(left[1] <= right[0] for left, right in zip(ranges, ranges[1:])),
            'Factory partitions overlap')
    missing = PAYLOADS.keys() - labels.keys()
    require(not missing, 'Both A and B slots are required. Missing partitions: ' + ', '.join(sorted(missing)))
    for label, (minor, size) in PAYLOADS.items():
        name = 'mmcblk0p' + str(minor)
        require(labels.get(label) == name and observed[name]['dev'] == '179:' + str(minor) and
                int(observed[name]['size']) * 512 == size,
                'Unqualified kernel/rootfs geometry or label')
    return labels


def qualify_layout(observed, expected, normal_slot, current_root, boot_settings,
                   mounted_devices, held_devices):
    """Exclude the original pair and all mounted/held targets before backup/stage.

    expected must be the independently reviewed, same-printer factory layout.
    mounted_devices are the major:minor fields from mountinfo; held_devices
    identify partitions with kernel block holders. The caller must refresh both
    immediately before a future write, not treat this result as a lasting lease.
    """
    require(observed == expected and bool(observed), 'Factory partition layout changed')
    pair(normal_slot)  # Validate before deriving the default root.
    require(boot_settings.get('boot_partition') == 'boot' + normal_slot and
            boot_settings.get('root_partition') == 'rootfs' + normal_slot and
            current_root == '/dev/mmcblk0p' + str(PAYLOADS['rootfs' + normal_slot][0]),
            'Running root and persistent normal pair do not match')
    labels = validate_partition_map(observed)
    require(observed[labels['rootfs' + normal_slot]]['dev'] in mounted_devices,
            'The original rootfs is not mounted; active-root evidence is incomplete')
    for label in pair(normal_slot):
        name = labels[label]
        require(observed[name]['dev'] not in mounted_devices and name not in held_devices,
                'Inactive target is mounted or held')
    canonical = json.dumps(observed, sort_keys=True, separators=(',', ':')).encode()
    return {'normal_slot': normal_slot, 'inactive_payloads': list(pair(normal_slot)),
            'layout_sha256': hashlib.sha256(canonical).hexdigest()}


def block_open(name, normal_slot=None):
    """Read recognized payloads; writes require an explicitly bound inactive pair."""
    require(name in PAYLOADS, 'Not a kernel/rootfs payload')
    if normal_slot is not None:
        require(name in pair(normal_slot), 'Refusing a write handle for the original/default pair')
    minor, size = PAYLOADS[name]
    access = os.O_RDONLY if normal_slot is None else os.O_RDWR | os.O_DSYNC | os.O_EXCL
    descriptor = os.open('/dev/mmcblk0p' + str(minor), access | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(descriptor)
        require(stat.S_ISBLK(info.st_mode) and info.st_rdev == os.makedev(179, minor),
                'Payload block identity mismatch')
        request = 0x80001272 | (struct.calcsize('P') << 16)
        actual = struct.unpack('Q', fcntl.ioctl(descriptor, request, bytes(8)))[0]
        require(actual == size, 'Payload block size mismatch')
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def stream_digest(source, size, destination=None, *, advance=None):
    """Read exactly one payload in bounded chunks; optionally copy it privately."""
    require(type(size) is int and size > 0, 'Invalid payload size')
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        data = source.read(min(CHUNK, remaining))
        require(data and len(data) <= min(CHUNK, remaining), 'Truncated or oversized payload read')
        digest.update(data)
        if destination is not None:
            require(destination.write(data) == len(data), 'Short private backup write')
        remaining -= len(data)
        if advance:
            advance(size - remaining, size)
    require(not source.read(1), 'Payload exceeds the qualified size')
    return digest.hexdigest()


def file_digest(path, size, *, advance=None):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(descriptor, 'rb') as source:
        info = os.fstat(source.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid() and
                stat.S_IMODE(info.st_mode) == 0o600 and info.st_size == size,
                'Unsafe or incorrectly sized private backup')
        return stream_digest(source, size, advance=advance)


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def byte_progress(label, output):
    """Show transfer progress. Callers announce checksum success separately."""
    last_percent = -1
    last_reported = -1

    def update(done, total):
        nonlocal last_percent, last_reported
        percent = done * 100 // total
        if percent == last_percent:
            return
        last_percent = percent
        blocks = percent // 5
        if sys.stdout.isatty():
            try:
                print(f'\r      {label} [{"#" * blocks}{"-" * (20 - blocks)}] {percent:3d}% '
                      f'({done / (1024 * 1024):,.1f}/{total / (1024 * 1024):,.1f} MiB)',
                      end='\n' if done == total else '', flush=True)
            except OSError:
                pass
        elif percent // 10 > last_reported or done == total:
            last_reported = percent // 10
            output(f'      {label}: {percent}% '
                   f'({done / (1024 * 1024):,.1f}/{total / (1024 * 1024):,.1f} MiB)')
    return update


def snapshot(name, target, expected_sha256, *, advance=None, progress=None):
    require(name in PAYLOADS, 'Not a kernel/rootfs payload')
    require(isinstance(expected_sha256, str) and re.fullmatch('[0-9a-f]{64}', expected_sha256),
            'Missing independently captured source digest')
    size = PAYLOADS[name][1]
    source_fd = block_open(name)
    with os.fdopen(source_fd, 'rb') as source:
        target_fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(target_fd, 'wb') as destination:
            copied = stream_digest(source, size, destination, advance=advance)
            if progress:
                progress('      Saving the backup to storage…')
            destination.flush()
            os.fsync(destination.fileno())
    if progress:
        progress('      Comparing the saved backup with the original…')
    require(copied == expected_sha256, 'Payload changed since inventory; retain partial backups')
    readback = byte_progress('Backup readback', progress) if progress else None
    if readback:
        readback(0, size)
    require(file_digest(target, size, advance=readback) == expected_sha256, 'Private backup readback failed')
    # Reopen the source for an independent pass, rather than trusting the copy.
    original = byte_progress('Original slot readback', progress) if progress else None
    if original:
        original(0, size)
    with os.fdopen(block_open(name), 'rb') as source:
        require(stream_digest(source, size, advance=original) == expected_sha256, 'Payload changed during backup')
    return {'name': name, 'size': size, 'sha256': expected_sha256}


def backup_pair(directory, normal_slot, machine_serial, layout_sha256, payload_sha256, *, progress=None):
    """Create a new private pair backup; failures retain all available evidence.

    The layout fingerprint and payload hashes must come from a separately
    qualified inventory. No readiness or recovery claim is made by this API.
    """
    names = pair(normal_slot)
    require(isinstance(machine_serial, str) and re.fullmatch('[0-9A-Fa-f]{14}', machine_serial),
            'Missing same-printer identity')
    require(isinstance(layout_sha256, str) and re.fullmatch('[0-9a-f]{64}', layout_sha256),
            'Missing qualified layout fingerprint')
    require(set(payload_sha256) == set(names), 'Expected both inactive payload fingerprints')
    for value in payload_sha256.values():
        require(isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value), 'Invalid payload fingerprint')
    directory = Path(directory).absolute()
    require(not any(parent.is_symlink() for parent in directory.parents), 'Unsafe backup parent path')
    parent = directory.parent.stat()
    require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == os.geteuid() and
            stat.S_IMODE(parent.st_mode) == 0o700, 'Backups require a private owned parent directory')
    space = os.statvfs(directory.parent)
    required = sum(PAYLOADS[name][1] for name in names) + 64 * 1024 * 1024
    require(space.f_bavail * space.f_frsize >= required, 'Insufficient free space for both backups and recovery state')
    directory.mkdir(mode=0o700, exist_ok=False)
    sync_directory(directory.parent)
    records = []
    for name in names:
        kind = 'kernel' if name.startswith('boot') else 'root filesystem'
        if progress:
            progress(f'Backing up the test slot {kind}…')
        advance = byte_progress(f'Copy {kind}', progress) if progress else None
        if advance:
            advance(0, PAYLOADS[name][1])
        records.append(snapshot(name, directory / (name + '.backup'), payload_sha256[name],
                                advance=advance, progress=progress))
        if progress:
            progress(f'      {kind.capitalize()} backup verified.')
    receipt = {'schema': 1, 'normal_slot': normal_slot, 'serial_number': machine_serial,
               'layout_sha256': layout_sha256, 'payloads': records,
               'scope': 'Private backup integrity only; boot, restoration and recovery not qualified.'}
    descriptor = os.open(directory / 'verified.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'w') as stream:
        json.dump(receipt, stream, sort_keys=True, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    sync_directory(directory)
    sync_directory(directory.parent)
    return receipt


def verify_pair(directory, normal_slot, machine_serial, layout_sha256, *, progress=None):
    """Revalidate saved backups before any future restore; never write a device."""
    directory = Path(directory)
    require(not directory.is_symlink(), 'Unsafe backup directory')
    info = directory.stat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and
            stat.S_IMODE(info.st_mode) == 0o700, 'Unsafe private backup directory')
    descriptor = os.open(directory / 'verified.json', os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_size <= 4096 and info.st_nlink == 1 and
                info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o600,
                'Unsafe backup verification receipt')
        receipt = json.loads(stream.read(4097))
    require(receipt.get('schema') == 1 and receipt.get('normal_slot') == normal_slot and
            receipt.get('serial_number') == machine_serial and receipt.get('layout_sha256') == layout_sha256,
            'Backup belongs to a different printer, layout or normal slot')
    records = receipt.get('payloads')
    require(isinstance(records, list) and len(records) == 2 and
            all(isinstance(record, dict) for record in records) and
            [record.get('name') for record in records] == list(pair(normal_slot)),
            'Backup receipt does not describe the complete inactive pair')
    for record in records:
        name = record['name']
        require(record.get('size') == PAYLOADS[name][1], 'Backup receipt geometry mismatch')
        kind = 'kernel' if name.startswith('boot') else 'root filesystem'
        size = record['size']
        advance = byte_progress(f'Verifying {kind} backup', progress) if progress else None
        if advance:
            advance(0, size)
        require(file_digest(directory / (name + '.backup'), size, advance=advance) == record.get('sha256'),
                'Private recovery backup is corrupt; retain all backups')
    return receipt
