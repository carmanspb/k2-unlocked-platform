#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Build pinned static ARM iw for the diagnostic's fixed capability query."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[2]
VERSION = '6.17'
IW_SHA256 = '7d182e498289ab39b257da6780d562e415377107f50358ee5b55b8cfe40b1e33'
NL_COMMIT = '40493a655d8caa2ccf5206dde1e733abe2920432'
NL_SHA256 = 'a3f0456006b72352f0ccc9a653eb2428a03bc3ff3c6987a858b0c060ac19b181'
ARCHIVES = {'iw': IW_SHA256, 'libnl-tiny': NL_SHA256}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def prepare_sources(args):
    for path, wanted in [(args.iw_archive, IW_SHA256), (args.libnl_archive, NL_SHA256)]:
        if digest(path.read_bytes()) != wanted:
            raise ValueError('Query-tool source checksum mismatch')
    output = args.output.resolve()
    marker = output / '.k2-iw-build'
    pin = digest(json.dumps(ARCHIVES, sort_keys=True).encode())
    if output.exists() and any(output.iterdir()):
        if not args.reuse or not marker.is_file() or marker.read_text().strip() != pin:
            raise ValueError('Use a fresh query-tool output or its marked cache with --reuse')
    else:
        output.mkdir(parents=True, exist_ok=True)
        for path in (args.iw_archive, args.libnl_archive):
            with tarfile.open(path) as archive:
                archive.extractall(output, filter='data')
        marker.write_text(pin + '\n')
    # Build outputs may be cached; the pinned archive's source files may not drift.
    for path in (args.iw_archive, args.libnl_archive):
        with tarfile.open(path) as archive:
            for member in archive.getmembers():
                if member.isfile() and (output / member.name).read_bytes() != archive.extractfile(member).read():
                    raise ValueError('Query-tool cached source differs from its pinned archive')
    return output


def checker():
    spec = importlib.util.spec_from_file_location('prepare', ROOT / 'compatibility-check/support/prepare-diagnostic.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.check_static_arm


def build(args):
    if args.jobs < 1:
        raise ValueError('Jobs must be positive')
    output = prepare_sources(args)
    iw = output / ('iw-' + VERSION)
    nl = output / ('libnl-tiny-' + NL_COMMIT)
    obj = output / 'libnl-build'
    compiler = args.cross_compile + 'gcc'
    env = dict(os.environ, SOURCE_DATE_EPOCH='0', LC_ALL='C')
    maps = lambda folder: [f'-ffile-prefix-map={folder}=.', f'-fmacro-prefix-map={folder}=.']
    flags = shlex.join(['-Os'] + maps(nl) + maps(obj))
    subprocess.run(['cmake', '-S', str(nl), '-B', str(obj), '-DCMAKE_SYSTEM_NAME=Linux',
                    '-DCMAKE_C_COMPILER=' + compiler, '-DCMAKE_C_FLAGS=' + flags], env=env, check=True)
    subprocess.run(['cmake', '--build', str(obj), '--target', 'nl-tiny-static',
                    '--parallel', str(args.jobs)], env=env, check=True)
    flags = shlex.join(['-Os', '-Wall', '-Wextra', '-Wno-unused-parameter',
                        '-Werror-implicit-function-declaration', '-DCONFIG_LIBNL20',
                        '-D_GNU_SOURCE', '-D__SANE_USERSPACE_TYPES__', '-I' + str(nl / 'include')] + maps(iw))
    subprocess.run(['make', '-C', str(iw), 'CC=' + shlex.quote(compiler), 'NO_PKG_CONFIG=1',
                    'CFLAGS=' + flags, 'LDFLAGS=-static',
                    'LIBS=' + shlex.quote(str(obj / 'libnl-tiny.a')) + ' -lm',
                    '-j' + str(args.jobs)], env=env, check=True)
    destination = output / 'artifacts'
    destination.mkdir(exist_ok=True)
    binary = destination / 'iw'
    shutil.copyfile(iw / 'iw', binary)
    subprocess.run([args.cross_compile + 'strip', '--strip-unneeded', str(binary)], check=True)
    binary.chmod(0o755)
    data = binary.read_bytes()
    checker()(data)
    if str(ROOT).encode() in data or str(output).encode() in data:
        raise ValueError('Query tool contains a local build path')
    manifest = {'schema': 1, 'tool': 'iw', 'version': VERSION, 'diagnostic_command': ['phy'],
                'archives': ARCHIVES, 'libnl_commit': NL_COMMIT,
                'build_script_sha256': digest(Path(__file__).read_bytes()),
                'compiler': subprocess.check_output([compiler, '-dumpfullversion'], text=True).strip(),
                'linkage': 'static-arm', 'files': {'iw': digest(data)}}
    (destination / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print('Built static ARM iw; no installation or network query performed.')


def load(folder):
    manifest_data = (folder / 'manifest.json').read_bytes()
    manifest = json.loads(manifest_data)
    if (not isinstance(manifest, dict) or manifest.get('schema') != 1 or manifest.get('tool') != 'iw' or
            manifest.get('version') != VERSION or manifest.get('diagnostic_command') != ['phy'] or
            manifest.get('archives') != ARCHIVES or manifest.get('libnl_commit') != NL_COMMIT or
            manifest.get('linkage') != 'static-arm' or not isinstance(manifest.get('files'), dict) or
            set(manifest['files']) != {'iw'} or
            manifest.get('build_script_sha256') != digest(Path(__file__).read_bytes())):
        raise ValueError('Expected the pinned iw capability-query artifact')
    data = (folder / 'iw').read_bytes()
    if len(data) > 2 * 1024 * 1024 or digest(data) != manifest['files']['iw']:
        raise ValueError('Query-tool checksum or size mismatch')
    checker()(data)
    return {'binary': data, 'manifest_sha256': digest(manifest_data)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--iw-archive', type=Path, required=True)
    parser.add_argument('--libnl-archive', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--reuse', action='store_true')
    parser.add_argument('--jobs', type=int, default=2)
    parser.add_argument('--cross-compile', default='arm-linux-gnueabihf-')
    try:
        build(parser.parse_args())
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Query-tool build failed: {error}\n')
