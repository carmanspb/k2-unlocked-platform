#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Package diagnostic tools for a stock-kernel RAM bootstrap; never deploys."""
import argparse
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import stat
import struct
import tarfile

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    'prepare', ROOT / 'compatibility-check/support/prepare-diagnostic.py'
)
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


def unpack_newc(archive):
    entries = []
    offset = 0
    while offset + 110 <= len(archive):
        if archive[offset : offset + 6] != b'070701':
            raise ValueError('Invalid diagnostic CPIO header')
        fields = [
            int(archive[offset + 6 + i * 8 : offset + 14 + i * 8], 16)
            for i in range(13)
        ]
        offset += 110
        length = fields[11]
        if not length or offset + length > len(archive) or archive[offset + length - 1]:
            raise ValueError('Invalid diagnostic CPIO name')
        name = archive[offset : offset + length - 1].decode()
        offset = (offset + length + 3) & ~3
        data = archive[offset : offset + fields[6]]
        if len(data) != fields[6]:
            raise ValueError('Truncated diagnostic CPIO entry')
        offset = (offset + fields[6] + 3) & ~3
        if name == 'TRAILER!!!':
            return entries
        if (
            name.startswith('/')
            or '..' in Path(name).parts
            or any(e[0] == name for e in entries)
        ):
            raise ValueError('Unsafe diagnostic CPIO name')
        entries.append((name, fields[1], data, fields[9], fields[10]))
    raise ValueError('Diagnostic CPIO has no trailer')


def bundle(archive, bootstrap, finish):
    entries = [('root', stat.S_IFDIR | 0o700, b'', 0, 0)]
    entries += [
        ('root/' + name, mode, data, major, minor)
        for name, mode, data, major, minor in unpack_newc(archive)
    ]
    entries += [
        ('bootstrap', stat.S_IFREG | 0o700, bootstrap, 0, 0),
        ('finish', stat.S_IFREG | 0o700, finish, 0, 0),
    ]
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w', format=tarfile.USTAR_FORMAT) as tar:
        for name, mode, data, major, minor in entries:
            item = tarfile.TarInfo(name)
            item.mode = stat.S_IMODE(mode)
            item.uid = item.gid = item.mtime = 0
            item.uname = item.gname = ''
            if stat.S_ISDIR(mode):
                item.type = tarfile.DIRTYPE
            elif stat.S_ISLNK(mode):
                if not name.startswith('root/bin/') or data != b'busybox':
                    raise ValueError('Unexpected diagnostic symlink')
                item.type, item.linkname = tarfile.SYMTYPE, 'busybox'
            elif stat.S_ISCHR(mode):
                if (name, major, minor) != ('root/dev/console', 5, 1):
                    raise ValueError('Unexpected diagnostic device node')
                item.type, item.devmajor, item.devminor = tarfile.CHRTYPE, major, minor
            elif stat.S_ISREG(mode):
                item.size = len(data)
            else:
                raise ValueError('Unexpected diagnostic file type')
            tar.addfile(item, io.BytesIO(data) if item.isreg() else None)
    return output.getvalue()


def build(args):
    manifest = json.loads((args.userspace / 'manifest.json').read_text())
    busybox = prepare.checked_file(args.userspace, manifest, 'busybox')
    logger = prepare.checked_file(args.userspace, manifest, 'k2-persist')
    slot_logger = prepare.checked_file(args.userspace, manifest, 'k2-slotlog')
    prepare.check_static_arm(busybox)
    prepare.check_static_arm(logger)
    prepare.check_slot_logger(slot_logger)
    for field, name in [('logger_source_sha256', 'persist.c'), ('slot_logger_source_sha256', 'slotlog.c')]:
        if manifest.get(field) != prepare.sha((ROOT / 'compatibility-check/runtime/diagnostic' / name).read_bytes()):
            raise ValueError('Rebuild userspace: logger sources changed')
    archive, compressed = prepare.ramdisk(busybox, logger, slot_logger)
    if compressed != prepare.checked_file(
        args.userspace, manifest, 'initramfs.cpio.gz'
    ):
        raise ValueError(
            'Rebuild userspace: diagnostic sources differ from its archive'
        )
    bootstrap = (ROOT / 'compatibility-check/runtime/diagnostic/stock-bootstrap').read_bytes()
    finish = (ROOT / 'compatibility-check/runtime/diagnostic/stock-finish').read_bytes()
    files = {
        'diagnostic-root.tar': bundle(archive, bootstrap, finish),
        'bootstrap': bootstrap,
        'finish': finish,
    }
    args.output.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        (args.output / name).write_bytes(data)
    result = {
        'schema': 1,
        'kind': 'stock-kernel-diagnostic-bootstrap',
        'staging_directory': '/mnt/UDISK/k2-unlocked-stock-control',
        'files': {
            name: hashlib.sha256(data).hexdigest() for name, data in files.items()
        },
        'busybox_sha256': hashlib.sha256(busybox).hexdigest(),
        'logger_sha256': hashlib.sha256(logger).hexdigest(),
        'slot_logger_sha256': hashlib.sha256(slot_logger).hexdigest(),
        'diagnostic_archive_sha256': hashlib.sha256(compressed).hexdigest(),
    }
    (args.output / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--userspace', type=Path, required=True)
    parser.add_argument(
        '--output', type=Path, required=True, help='New local artifact directory'
    )
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, ValueError, KeyError, struct.error) as error:
        parser.exit(1, f'Stock bootstrap preparation failed: {error}\n')
