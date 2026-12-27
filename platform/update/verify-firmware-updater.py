#!/usr/bin/env python3
"""Check the actual downloadable updater against the installed launcher contract."""
import gzip
import hashlib
import json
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


def verify(path, firmware):
    files = members(path)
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
