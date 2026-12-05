# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Pack an assembled root filesystem into a K2 slot with a local APK overlay."""
import hashlib
from pathlib import Path
import subprocess
import tempfile

MIB = 1024 * 1024
SLOT_SIZE = 300 * MIB
BASE_LIMIT = 160 * MIB
WRITABLE_SIZE = 128 * MIB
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
        base = slot / 'base.squashfs'
        with rootfs_tar.open('rb') as source:
            subprocess.run(['sqfstar', '-numeric-owner', '-default-uid', '0', '-default-gid', '0',
                            '-no-progress', '-processors', '4', '-b', '256K', '-comp', 'zstd', base],
                           stdin=source, check=True, timeout=180, stdout=subprocess.DEVNULL)
        if base.stat().st_size > BASE_LIMIT:
            raise ValueError('Compressed root filesystem exceeds the 160 MiB slot budget')
        subprocess.run([compiler, '-static', '-Os', '-Wall', '-Wextra', '-Werror',
                        INIT_SOURCE, '-o', slot / 'sbin/init'], check=True, timeout=120)
        make_ext4(upper, slot / 'writable.ext4', WRITABLE_SIZE)
        image = work / 'rootfs.ext4'
        make_ext4(slot, image, SLOT_SIZE, ('-N', '128', '-J', 'size=4'))
        destination.hardlink_to(image)
        immutable = {}
        for name in ('base.squashfs', 'sbin/init'):
            with (slot / name).open('rb') as stream:
                immutable[name] = hashlib.file_digest(stream, 'sha256').hexdigest()
        return {'layout': 'squashfs-overlay', 'compressed_bytes': base.stat().st_size,
                'writable_image_bytes': WRITABLE_SIZE, 'immutable_sha256': immutable}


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
