# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Pack an assembled root filesystem into a K2 slot with a local APK overlay."""
from pathlib import Path
import subprocess
import tarfile
import struct
import re
import tempfile

MIB = 1024 * 1024
SLOT_SIZE = 300 * MIB
SAFETY_RESERVE = 16 * MIB
MIN_WRITABLE = 32 * MIB
WRITABLE_INODES = 16_384
WRITABLE_JOURNAL_MIB = 4
INIT_SOURCE = Path(__file__).with_name('slot-overlay-init.c')


def build_slot_rootfs(rootfs_tar, destination, compiler):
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
        make_ext4(upper, writable, writable_size,
                  ('-N', str(WRITABLE_INODES), '-J', f'size={WRITABLE_JOURNAL_MIB}'))
        image = work / 'rootfs.ext4'
        make_ext4(slot, image, SLOT_SIZE, ('-N', '128', '-J', 'size=4'))
        verify_capacity(image, writable_size)
        destination.hardlink_to(image)
        return {'layout': 'squashfs-overlay', 'compressed_bytes': base.stat().st_size,
                'writable_image_bytes': writable_size,
                'writable_fresh_free_bytes': ext4_free_bytes(writable),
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
    size = ((available - SAFETY_RESERVE) // MIB) * MIB
    if size < MIN_WRITABLE:
        raise ValueError('SquashFS leaves insufficient space for a safe writable overlay')
    probe.unlink()
    return size


def verify_capacity(image, writable_size):
    result = subprocess.run(['debugfs', '-R', 'stat /writable.ext4', image],
                            check=True, capture_output=True, text=True, timeout=60)
    match = re.search(r'Blockcount:\s*(\d+)', result.stdout)
    if not match:
        raise ValueError('Unable to verify writable image allocation')
    allocated = min(writable_size, int(match[1]) * 512)
    if ext4_free_bytes(image) < writable_size - allocated + SAFETY_RESERVE // 2:
        raise ValueError('Outer slot cannot safely hold a full writable overlay')


def make_ext4(tree, image, size, options=()):
    # Populate from a numeric-owner archive to avoid inheriting host IDs.
    with tempfile.NamedTemporaryFile(dir=image.parent) as archive:
        subprocess.run(['tar', '--owner=0', '--group=0', '-C', tree, '-cf', '-', '.'],
                       stdout=archive, check=True, timeout=120)
        with image.open('xb') as stream:
            stream.truncate(size)
        subprocess.run(['mke2fs', '-q', '-F', '-t', 'ext4', '-m', '0', *options, '-d', archive.name, image],
                       check=True, timeout=120)
    subprocess.run(['e2fsck', '-fn', image], check=True, timeout=60, capture_output=True)
