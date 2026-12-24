# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Stage verified Alpine source files separately from generated Platform layers."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'shared'))
from build_cache import cached

PROFILE = ROOT / 'platform/rootfs/profiles/system'


def inputs(profile):
    runtime = json.loads((profile / 'alpine.lock.json').read_text())
    media = json.loads((profile / 'media-runtime.lock.json').read_text())
    tools = json.loads((profile / 'python-build-apks.lock.json').read_text())
    groups = {'alpine': [runtime['base'], *runtime['packages'], *media['packages']],
              'wheel-apks': tools}
    records = {}
    for folder, items in groups.items():
        for item in items:
            name = item['file']
            if not re.fullmatch(r'[A-Za-z0-9_+.-]+\.(apk|tar\.gz)', name):
                raise ValueError('Invalid Alpine input name')
            if not re.fullmatch('[0-9a-f]{64}', item['sha256']):
                raise ValueError('Invalid Alpine checksum')
            if not item['url'].startswith('https://dl-cdn.alpinelinux.org/alpine/'):
                raise ValueError('Unexpected Alpine source')
            key = (folder, name)
            if records.setdefault(key, item)['sha256'] != item['sha256']:
                raise ValueError('Conflicting Alpine input pins')
    return records


def identity(records):
    pins = sorted((folder, name, item['sha256']) for (folder, name), item in records.items())
    return hashlib.sha256(json.dumps(pins, separators=(',', ':')).encode()).hexdigest()


def transfer(records, snapshot, downloads, publish):
    def copy(entry):
        (folder, _), item = entry
        blob = dict(item, file=item['sha256'])
        if publish:
            cached(blob, snapshot, True)
            return
        source = cached(blob, snapshot, False)
        target = downloads / folder
        target.mkdir(parents=True, exist_ok=True)
        # Use the same atomic checksum validation as the network download path.
        cached(dict(item, url=source.resolve().as_uri()), target, True)

    if publish:
        snapshot.mkdir(parents=True, exist_ok=False)
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(copy, records.items()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['key', 'collect', 'restore'])
    parser.add_argument('--snapshot', type=Path)
    parser.add_argument('--downloads', type=Path, default=Path('work/ci/downloads'))
    args = parser.parse_args()
    records = inputs(PROFILE)
    if args.command == 'key':
        print(identity(records))
    elif not args.snapshot:
        parser.error('--snapshot is required for collect and restore')
    else:
        transfer(records, args.snapshot, args.downloads, args.command == 'collect')
