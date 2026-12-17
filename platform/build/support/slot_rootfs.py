# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Pack an assembled root filesystem into a K2 slot with a local APK overlay."""
from pathlib import Path
import subprocess
import tarfile
import struct
import filecmp
import re
import tempfile

MIB = 1024 * 1024
SLOT_SIZE = 300 * MIB
SAFETY_RESERVE = 8 * MIB
MIN_WRITABLE = 32 * MIB
# Allow space for the new file’s extent tree before rounding down.
EXTENT_ALLOWANCE = 64 * 1024
WRITABLE_INODES = 16_384
WRITABLE_JOURNAL_MIB = 4
INIT_SOURCE = Path(__file__).with_name('slot-overlay-init.c')


def build_slot_rootfs(rootfs_tar, destination, compiler, upper_tar=None):
    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError(f'Slot image already exists: {destination}')
    machine = subprocess.check_output([compiler, '-dumpmachine'], text=True, timeout=10).strip()
    if not machine.startswith('arm') or '-linux-musl' not in machine:
        raise ValueError('Provide an ARM Linux musl cross compiler')
    with tempfile.TemporaryDirectory(prefix='.slot-image-', dir=destination.parent) as directory:
        work = Path(directory)
        slot = work / 'slot'
        for name in ('dev', 'lower', 'newroot', 'sbin', 'writable'):
            (slot / name).mkdir(parents=True, exist_ok=True)
        upper = work / 'upper'
        (upper / 'upper').mkdir(mode=0o755, parents=True)
        (upper / 'work').mkdir(mode=0o700)
        copy_build_identity(rootfs_tar, slot)
        base = slot / 'base.squashfs'
        with rootfs_tar.open('rb') as source:
            subprocess.run(['sqfstar', '-numeric-owner', '-default-uid', '0', '-default-gid', '0',
                            '-no-progress', '-processors', '4', '-b', '256K', '-comp', 'zstd', base],
                           stdin=source, check=True, timeout=180, stdout=subprocess.DEVNULL)
        subprocess.run([compiler, '-static', '-Os', '-Wall', '-Wextra', '-Werror',
                        INIT_SOURCE, '-o', slot / 'sbin/init'], check=True, timeout=120)
        writable_size = writable_capacity(slot, work)
        writable = slot / 'writable.ext4'
        make_ext4(upper_tar or upper, writable, writable_size,
                  ('-N', str(WRITABLE_INODES), '-J', f'size={WRITABLE_JOURNAL_MIB}'))
        free = ext4_free_bytes(writable)
        if upper_tar and free < MIN_WRITABLE:
            raise ValueError('Less than 32 MiB free after installing the overlay')
        image = work / 'rootfs.ext4'
        make_ext4(slot, image, SLOT_SIZE, ('-N', '128', '-J', 'size=4'))
        preallocate(image, writable)
        destination.hardlink_to(image)
        return {'layout': 'squashfs-overlay', 'compressed_bytes': base.stat().st_size,
                'writable_image_bytes': writable_size,
                'writable_fresh_free_bytes': free,
                'writable_preallocated': True, 'outer_free_bytes': ext4_free_bytes(image),
                'writable_inode_target': WRITABLE_INODES,
                'writable_journal_bytes': WRITABLE_JOURNAL_MIB * MIB}


def copy_build_identity(rootfs_tar, slot):
    with tarfile.open(rootfs_tar, 'r:*') as archive:
        records = [entry for entry in archive if entry.name.removeprefix('./') == 'etc/k2-unlocked/build.json']
        if len(records) != 1 or not records[0].isfile() or not 0 < records[0].size <= 4096:
            return
        with archive.extractfile(records[0]) as identity:
            (slot / 'k2-build.json').write_bytes(identity.read())


def ext4_free_bytes(image):
    with image.open('rb') as stream:
        stream.seek(1024)
        superblock = stream.read(1024)
    if len(superblock) != 1024 or superblock[56:58] != b'\x53\xef':
        raise ValueError('Invalid ext4 capacity probe')
    free_blocks = struct.unpack_from('<I', superblock, 12)[0]
    shift = struct.unpack_from('<I', superblock, 24)[0]
    return free_blocks << (10 + shift)


def writable_capacity(slot, work):
    probe = work / 'capacity.ext4'
    make_ext4(slot, probe, SLOT_SIZE, ('-N', '128', '-J', 'size=4'))
    available = ext4_free_bytes(probe)
    size = ((available - SAFETY_RESERVE - EXTENT_ALLOWANCE) // MIB) * MIB
    if size < MIN_WRITABLE:
        raise ValueError('SquashFS leaves insufficient space for a safe writable overlay')
    probe.unlink()
    return size


def preallocate(image, writable):
    # mke2fs skips zero blocks even when the source file is fully allocated.
    # Reserve those holes in the outer ext4 itself, leaving populated blocks intact.
    size = writable.stat().st_size
    last = size // block_size(image) - 1
    subprocess.run(['debugfs', '-w', '-R', f'fallocate /writable.ext4 0 {last}', image],
                   check=True, capture_output=True, timeout=120)
    subprocess.run(['e2fsck', '-fn', image], check=True, timeout=60, capture_output=True)
    verify_capacity(image, size)
    subprocess.run(['debugfs', '-R', 'dump /writable.ext4 readback.img', image],
                   cwd=image.parent, check=True, capture_output=True, timeout=120)
    if not filecmp.cmp(writable, image.parent / 'readback.img', shallow=False):
        raise ValueError('Preallocation changed the writable image')


def block_size(image):
    with image.open('rb') as stream:
        stream.seek(1024 + 24)
        return 1024 << struct.unpack('<I', stream.read(4))[0]


def verify_capacity(image, writable_size):
    # Count logical ranges, not inode block counts (which include extent metadata).
    result = subprocess.run(['debugfs', '-R', 'extents -l /writable.ext4', image],
                            check=True, capture_output=True, text=True, timeout=60)
    next_block = 0
    for start, end in re.findall(r'^\s*\d+/\s*\d+\s+\d+/\s*\d+\s+(\d+)\s*-\s*(\d+)',
                                 result.stdout, re.MULTILINE):
        if int(start) != next_block:
            raise ValueError('Hole in writable image allocation')
        next_block = int(end) + 1
    if next_block * block_size(image) != writable_size:
        raise ValueError('Incomplete writable image allocation')
    if ext4_free_bytes(image) < SAFETY_RESERVE:
        raise ValueError('Insufficient outer slot reserve')


def make_ext4(tree, image, size, options=()):
    if tree.is_dir():
        with tempfile.NamedTemporaryFile(dir=image.parent) as archive:
            subprocess.run(['tar', '--owner=0', '--group=0', '-C', tree, '-cf', '-', '.'],
                           stdout=archive, check=True, timeout=120)
            return make_ext4(Path(archive.name), image, size, options)
    with image.open('xb') as stream:
        stream.truncate(size)
    subprocess.run(['mke2fs', '-q', '-F', '-t', 'ext4', '-m', '0', *options, '-d', tree, image],
                   check=True, timeout=120)
    subprocess.run(['e2fsck', '-fn', image], check=True, timeout=60, capture_output=True)
