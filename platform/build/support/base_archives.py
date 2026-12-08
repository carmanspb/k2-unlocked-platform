# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Reuse CI's unversioned Alpine and Linux-base tar files with versioned manifests."""
import json
import os
from pathlib import Path
import tarfile
import tempfile

from rootfs_layers import digest, read_rootfs, write_json
from build_identity import checked_version

STAGES = {'alpine', 'linux-base'}
NAMES = ('rootfs.tar', 'manifest.json')


def manifest_inputs(folder, receipt):
    manifest = json.loads((folder / 'manifest.json').read_text())
    expected = receipt['files']
    prefix = Path('platform/artifacts') / checked_version(manifest['platform_version']) / folder.name
    if (expected[(prefix / 'manifest.json').as_posix()] != digest(folder / 'manifest.json') or
            expected[(prefix / 'rootfs.tar').as_posix()] != manifest['artifacts']['rootfs.tar']['sha256']):
        raise ValueError('Base archive parent receipt differs from manifest')
    del manifest['platform_version']
    return manifest


def check_unversioned(archive, manifest):
    if manifest.get('build_mode') or manifest.get('source_revision'):
        raise ValueError('Explicitly versioned local builds cannot supply a shared base archive')
    with tarfile.open(archive) as tar:
        if 'etc/k2-unlocked/build.json' in tar.getnames():
            raise ValueError('Base archive contains explicit Platform identity')
        member = tar.getmember('usr/lib/os-release')
        if not member.isfile() or member.size > 65536:
            raise ValueError('Invalid base archive os-release')
        with tar.extractfile(member) as stream:
            if any(line.startswith(b'K2_PLATFORM_VERSION=') for line in stream):
                raise ValueError('Base archive contains a Platform version stamp')


def restore(source, target, stage, profile, record, key, version):
    if record['input_sha256'] != key:
        return False
    if any((source / name).is_symlink() for name in NAMES):
        raise ValueError('Unexpected link in base archive source')
    previous = checked_version(json.loads((source / 'manifest.json').read_text())['platform_version'])
    archive, manifest = read_rootfs(source, profile, previous)
    original = Path('platform/artifacts') / previous / stage
    verified = {(original / 'rootfs.tar').as_posix(): manifest['artifacts']['rootfs.tar']['sha256'],
                (original / 'manifest.json').as_posix(): digest(source / 'manifest.json')}
    if record['files'] != verified:
        raise ValueError('Base archive differs from its original build receipt')
    check_unversioned(archive, manifest)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / stage
        staged.mkdir()
        os.link(archive, staged / 'rootfs.tar')
        write_json(staged / 'manifest.json', dict(manifest, platform_version=version))
        current = Path('platform/artifacts') / version / stage
        files = {(current / 'rootfs.tar').as_posix(): manifest['artifacts']['rootfs.tar']['sha256'],
                 (current / 'manifest.json').as_posix(): digest(staged / 'manifest.json')}
        write_json(staged / 'ci-provenance.json', dict(record, files=files,
                   built_for_version=record.get('built_for_version', previous)))
        staged.rename(target)
    return True


def remember(source, cache):
    if cache.is_dir():
        return
    cache.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache.parent) as tmp:
        staged = Path(tmp) / 'archive'
        staged.mkdir()
        for name in (*NAMES, 'ci-provenance.json'):
            os.link(source / name, staged / name)
        staged.rename(cache)
