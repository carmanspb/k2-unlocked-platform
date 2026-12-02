#!/usr/bin/env python3
"""Extract Wi-Fi-only provisioning from a previously qualified private profile."""
# SPDX-License-Identifier: GPL-2.0-only
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil


WIFI_FILES = {
    'network-profile': 64,
    'country': 8,
    'expected_mac': 32,
    'wpa_supplicant.conf': 65536,
    'brcmfmac43456-sdio.bin': 4 * 1024 * 1024,
    'brcmfmac43456-sdio.txt': 65536,
    'radio-country.get': 1024,
    'radio-country.expected': 1024,
}


def profile_files(source):
    manifest = json.loads((source / 'manifest.json').read_text())
    if (manifest.get('distributable') is not False or
            manifest.get('profile') != 'k2-minimal-private-v2'):
        raise ValueError('Expected a private K2 printer profile')
    files = {}
    for name, limit in WIFI_FILES.items():
        path = source / name
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
            raise ValueError('Invalid Wi-Fi profile file: ' + name)
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest['files'].get(name):
            raise ValueError('Wi-Fi profile checksum differs: ' + name)
        files[name] = data
    country = files['country'].strip()
    if (files['network-profile'] != b'k2-minimal-private-v2\n' or
            not re.fullmatch(rb'00|[A-Z]{2}', country) or
            not re.fullmatch(rb'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\n', files['expected_mac'])):
        raise ValueError('Invalid Wi-Fi identity or country')
    lines = files['wpa_supplicant.conf'].splitlines()
    if [line.strip() for line in lines if line.strip().startswith(b'country=')] != [b'country=' + country]:
        raise ValueError('Supplicant country differs from the qualified profile')
    return files


def prepare(source, target, radio_only=False):
    files = profile_files(source)
    if radio_only:
        del files['wpa_supplicant.conf']
        del files['network-profile']
    target.mkdir(mode=0o700)
    try:
        for name, data in files.items():
            with (target / name).open('xb') as stream:
                stream.write(data)
            (target / name).chmod(0o600)
    except (OSError, ValueError):
        shutil.rmtree(target)
        raise


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--radio-only', action='store_true', help='Exclude Wi-Fi connection settings')
    args = parser.parse_args()
    try:
        prepare(args.profile, args.output, args.radio_only)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, 'Wi-Fi preparation stopped: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
