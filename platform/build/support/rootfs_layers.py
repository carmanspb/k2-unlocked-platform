# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Artifact paths and checksum contract shared by the Platform builders."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'shared'))
from build_identity import platform_version


def release_version():
    return platform_version(ROOT, override=os.environ.get('K2_PLATFORM_RELEASE_VERSION') or None)


def artifact_root(override=None):
    return (override or ROOT / 'platform/artifacts') / release_version()


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read_rootfs(directory, profile, version):
    manifest = json.loads((directory / 'manifest.json').read_text())
    archive = directory / 'rootfs.tar'
    record = manifest.get('artifacts', {}).get('rootfs.tar', {})
    if (manifest.get('schema') != 1 or manifest.get('profile') != profile or
            manifest.get('platform_version') != version or
            manifest.get('contains_credentials') is not False or
            manifest.get('contains_printer_identity') is not False or
            record.get('bytes') != archive.stat().st_size or record.get('sha256') != digest(archive)):
        raise ValueError(f'Expected a verified {profile} rootfs for Platform {version}: {directory}')
    return archive, manifest


def publish_rootfs(archive, manifest, output, version):
    if output.exists() or output.is_symlink():
        raise ValueError(f'Artifact directory already exists: {output}')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.rootfs-', dir=output.parent) as work:
        staged = Path(work) / 'artifact'
        staged.mkdir()
        exported = staged / 'rootfs.tar'
        shutil.copyfile(archive, exported)
        record = dict(manifest, platform_version=version,
                      artifacts={'rootfs.tar': {'sha256': digest(exported), 'bytes': exported.stat().st_size}})
        (staged / 'manifest.json').write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')
        staged.rename(output)
