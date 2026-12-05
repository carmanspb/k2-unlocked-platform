#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Extract a pinned stock supplicant runtime for private development checks."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
ROOTFS_SHA256 = '2ba6f51e5d20dbc67d3f19631536078968eeb15283251258b7276090dff4125f'
SOURCE_NAMES = ('network-input.c', 'network-check', 'network-dhcp')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sources():
    return {name: sha((ROOT / 'compatibility-check/runtime/diagnostic' / name).read_bytes()) for name in SOURCE_NAMES}


def validate_name(name):
    if name not in ('wpa_supplicant',) and not re.fullmatch(r'lib/[A-Za-z0-9_.+-]+', name):
        raise ValueError('Unexpected operator runtime path')


def static_tools():
    spec=importlib.util.spec_from_file_location('diagnostic_wpa',ROOT/'compatibility-check/developer/build-wpa.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def load(folder):
    manifest_data = (folder / 'manifest.json').read_bytes()
    manifest = json.loads(manifest_data)
    static=manifest.get('schema')==2 and manifest.get('kind')=='static-wpa2-psk'
    if not static and (manifest.get('schema') != 1 or manifest.get('stock_rootfs_sha256') != ROOTFS_SHA256):
        raise ValueError('Expected pinned stock or static diagnostic supplicant runtime')
    if manifest.get('sources') != sources():
        raise ValueError('Operator check sources changed; rebuild runtime')
    files = {}
    if not isinstance(manifest.get('files'), dict) or not (1 if static else 3) <= len(manifest['files']) <= 32:
        raise ValueError('Unexpected runtime file list')
    total = 0
    for name, digest in manifest['files'].items():
        validate_name(name)
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError('Invalid operator runtime file')
        data = path.read_bytes(); total += len(data)
        if sha(data) != digest or data[:6] != b'\x7fELF\x01\x01' or int.from_bytes(data[18:20], 'little') != 40:
            raise ValueError('Operator runtime hash or ARM ELF mismatch')
        files[name] = data
    if static:
        if set(files)!={'wpa_supplicant'}:raise ValueError('Unexpected static runtime files')
        static_tools().validate_manifest(manifest.get('supplicant_manifest',{}),files['wpa_supplicant'])
    if total > 16 * 1024 * 1024 or not ({'wpa_supplicant'} if static else {'wpa_supplicant', 'lib/ld-linux-armhf.so.3'}) <= files.keys():
        raise ValueError('Incomplete or oversized operator runtime')
    return {'files': files, 'manifest_sha256': sha(manifest_data), 'sources': sources(), 'static': static}


def build_static_runtime(args):
    artifact=static_tools().load(args.static_supplicant)
    args.output.mkdir(mode=0o700,parents=True,exist_ok=False)
    (args.output/'wpa_supplicant').write_bytes(artifact['binary']);(args.output/'wpa_supplicant').chmod(0o700)
    manifest={'schema':2,'kind':'static-wpa2-psk','scope':'Development-only minimal supplicant; no credentials.',
              'sources':sources(),'files':{'wpa_supplicant':sha(artifact['binary'])},'supplicant_manifest':artifact['manifest']}
    (args.output/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    load(args.output)
    print('Prepared static supplicant runtime; no stock libraries or credentials included.')
    return


def build(args):
    if getattr(args,'static_supplicant',None):
        return build_static_runtime(args)
    if sha(args.rootfs.read_bytes()) != ROOTFS_SHA256:
        raise ValueError('Expected official K2 Plus 1.1.8.0 rootfs')
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='operator-runtime-') as temporary:
        stock = Path(temporary) / 'rootfs'
        subprocess.run(['unsquashfs', '-no-progress', '-d', str(stock), str(args.rootfs.resolve()),
                        'lib', 'usr/lib', 'usr/sbin/wpa_supplicant', 'usr/sbin/wpad'],
                       check=True, stdout=subprocess.DEVNULL)
        paths = {'wpa_supplicant': stock / 'usr/sbin/wpa_supplicant',
                 'lib/ld-linux-armhf.so.3': stock / 'lib/ld-linux-armhf.so.3'}
        # Resolve links inside the extracted firmware root, never the host's /lib.
        def resolve(path):
            for _ in range(16):
                if not path.is_symlink():
                    path.resolve().relative_to(stock.resolve()); return path
                target = Path(os.readlink(path))
                path = stock / str(target).lstrip('/') if target.is_absolute() else path.parent / target
            raise ValueError('Stock runtime symlink loop')
        pending = list(paths.values()); seen = set()
        while pending:
            source = resolve(pending.pop())
            if source in seen: continue
            seen.add(source)
            dynamic = subprocess.check_output(['arm-linux-gnueabihf-readelf', '-d', str(source)], text=True)
            for name in re.findall(r'\(NEEDED\).*?\[(.*?)\]', dynamic):
                validate_name('lib/' + name)
                if 'lib/' + name in paths: continue
                candidates = [stock / 'lib' / name, stock / 'usr/lib' / name]
                found = next((p for p in candidates if p.exists() or p.is_symlink()), None)
                if found is None: raise ValueError('Unresolved stock supplicant library')
                paths['lib/' + name] = found; pending.append(found)
        files = {}
        for name, path in paths.items():
            data = resolve(path).read_bytes(); destination = args.output / name
            destination.parent.mkdir(mode=0o700, exist_ok=True)
            destination.write_bytes(data); destination.chmod(0o700)
            files[name] = sha(data)
    manifest = {'schema': 1, 'stock_rootfs_sha256': ROOTFS_SHA256,
                'scope': 'Development-only stock supplicant; no credentials; not a release payload.',
                'sources': sources(), 'files': files}
    (args.output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    load(args.output)
    print('Prepared pinned stock supplicant runtime; no credentials collected or printer changes made.')


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    inputs=parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--rootfs',type=Path)
    inputs.add_argument('--static-supplicant',type=Path)
    parser.add_argument('--output', type=Path, required=True)
    build(parser.parse_args())
