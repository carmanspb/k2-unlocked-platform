#!/usr/bin/env python3
"""Check the actual downloadable updater against the installed launcher contract."""
import gzip
import hashlib
import json
import runpy
from pathlib import Path
import subprocess
import sys
import tempfile


def members(path):
    if not 0 < path.stat().st_size <= 64 << 20:
        raise ValueError('Invalid updater size')
    files = {}
    with gzip.open(path) as stream:
        while True:
            header = stream.read(110)
            if len(header) != 110 or not header.startswith(b'070701'):
                raise ValueError('Invalid CPIO header')
            mode, size, length = [int(header[i:i + 8], 16) for i in (14, 54, 94)]
            if length > 512 or size > 64 << 20:
                raise ValueError('Invalid CPIO entry')
            name = stream.read(length)
            stream.read(-(110 + length) % 4)
            if name == b'TRAILER!!!\0':
                break
            if not files and (name != b'handoff.py\0' or mode != 0o100600 or not 0 < size <= 65536):
                raise ValueError('Installed launcher cannot extract handoff')
            data = stream.read(size)
            stream.read(-size % 4)
            key = name[:-1].decode()
            if len(data) != size or key in files or not name.endswith(b'\0'):
                raise ValueError('Invalid updater member')
            files[key] = data
        if stream.read(512).strip(b'\0') or stream.read(1):
            raise ValueError('Unexpected trailing data')
    return files


def verify_migration(files):
    # An updater assembled from a stale retained tool artifact must not pass
    # qualification against the selected source. Verify the actual members.
    for name in ('firmware_config.py', 'firmware_ram.py'):
        if files.get('installer/' + name) != Path(__file__).with_name(name).read_bytes():
            raise ValueError('Updater has stale migration source: ' + name)
    helper = files.get('installer/settings', b'')
    if not all(flag in helper for flag in (b'merge-settings', b'merge-template', b'cartographer.cfg or print-watch.cfg; also creality-bridge.cfg')):
        raise ValueError('Updater lacks managed-settings-aware helper')
    for name in ('K2Plus.cfg', 'K2Pro.cfg', 'printer-overrides.cfg',
                 'cartographer-K2Plus.cfg', 'cartographer-K2Pro.cfg', 'print-watch.cfg', 'creality-bridge.cfg'):
        template = files.get('installer/' + name, b'')
        if not template or len(template) > 8 << 20 or b'#*#' in template:
            raise ValueError('Updater has invalid settings template: ' + name)


def verify_display_assets(files):
    here = Path(__file__).resolve().parent
    assets = runpy.run_path(str(here / 'pack-maintenance-initramfs.py'))['artwork_files']()
    for name, source in assets.items():
        if files.get('installer/' + name) != source.read_bytes():
            raise ValueError('Updater has missing or stale maintenance artwork: ' + name)
    if files.get('installer/maintenance_screen.py') != (here / 'maintenance_screen.py').read_bytes():
        raise ValueError('Updater has stale maintenance screen source')


def verify(path, firmware):
    files = members(path)
    verify_migration(files)
    verify_display_assets(files)
    with firmware.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    if json.loads(files['target.json'])['sha256'] != digest:
        raise ValueError('Updater belongs to a different firmware archive')
    if files['bin/k2-splash'][18:20] != b'\x28\x00':
        raise ValueError('Expected ARM chamber capture helper')
    with tempfile.TemporaryDirectory() as work:
        script = Path(work) / 'handoff.py'
        script.write_bytes(files['handoff.py'])
        subprocess.run([sys.executable, '-IB', script, '--verify-package', firmware], check=True)
        subprocess.run(['sh', '-n'], input=files['installer/probes'], check=True)
        for name, data in files.items():
            if name.startswith('installer/') and (name.endswith('.py') or name == 'installer/boot-selection'):
                (Path(work) / Path(name).name).write_bytes(data)
        subprocess.run([sys.executable, '-IB', '-c',
                        'import sys; sys.path.insert(0, sys.argv[1]); import firmware_ram, shared_transaction',
                        work], check=True)
    print('Verified updater handoff, candidate device trees, RAM dependencies and firmware binding')


if __name__ == '__main__':
    verify(*map(Path, sys.argv[1:]))
