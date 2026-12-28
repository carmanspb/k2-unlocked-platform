# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Recover individually verified layers from an ancestor Platform release."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile

from rootfs_layers import digest

LAYERS = ('kernel', 'diagnostic-userspace', 'compatibility-rootfs', 'compatibility-bundle')
DIAGNOSTICS = 'diagnostic-userspace.tar.gz'
METADATA = 'distribution-assets.json'
COMPAT_METADATA = 'compatibility-assets.json'
BUNDLE = ('kernel-test.py', 'kernel-test.zip', 'kernel-test.zip.sha256')


def export_layers(source, destination, records):
    with tarfile.open(destination / DIAGNOSTICS, 'w:gz') as archive:
        for name in sorted(records['diagnostic-userspace']['files']):
            archive.add(source / name, arcname=Path(name).name, recursive=False)
    manifest = source / 'compatibility-check/artifacts/compatibility-rootfs/manifest.json'
    return {'layers': {stage: records[stage] for stage in LAYERS},
            'compatibility_rootfs_manifest': manifest.read_text()}


def inventory(repository, cache):
    index = cache / 'releases.json'
    if not index.exists():
        pages = subprocess.check_output(['gh', 'api', '--paginate', '--slurp',
                                         f'repos/{repository}/releases?per_page=100'])
        releases = [item for page in json.loads(pages) for item in page]
        index.write_text(json.dumps(releases))
    return json.loads(index.read_text())


def download(repository, cache, asset):
    expected = (asset.get('digest') or '').removeprefix('sha256:')
    if not re.fullmatch('[0-9a-f]{64}', expected):
        raise ValueError('Missing release asset SHA-256')
    path = cache / expected
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as output:
            temporary = Path(output.name)
            try:
                subprocess.run(['gh', 'api', '-H', 'Accept: application/octet-stream',
                                f'repos/{repository}/releases/assets/{int(asset["id"])}'], stdout=output, check=True)
                output.flush()
                if digest(temporary) != expected:
                    raise ValueError('Downloaded release asset checksum differs')
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
    return path


def ancestor_revision(root, tag):
    if not re.fullmatch(r'(?:compatibility-)?v[0-9]+\.[0-9]+\.[0-9]+(?:-(?:alpha|beta|rc)\.[0-9]+)?', tag):
        return None
    revision = subprocess.run(['git', 'rev-parse', '--verify', '--quiet', f'refs/tags/{tag}^{{commit}}'],
                              cwd=root, capture_output=True, text=True)
    if revision.returncode:
        return None
    sha = revision.stdout.strip()
    status = subprocess.run(['git', 'merge-base', '--is-ancestor', sha, 'HEAD'], cwd=root)
    if status.returncode > 1:
        status.check_returncode()
    return sha if status.returncode == 0 else None


def stage_directory(root, stage, files):
    base = root / ('kernel/artifacts' if stage == 'kernel' else f'compatibility-check/artifacts/{stage}')
    parents = {(root / name).parent for name in files}
    if len(parents) != 1:
        raise ValueError('Expected one release output directory')
    parent, = parents
    if (any(Path(name).is_absolute() or '..' in Path(name).parts for name in files) or
            (parent.parent if stage == 'kernel' else parent) != base):
        raise ValueError('Unexpected release output path')
    return base, parent.relative_to(base)


def unpack_tar(archive_path, output, names):
    with tarfile.open(archive_path) as archive:
        members = archive.getmembers()
        if sorted(member.name for member in members) != sorted(names) or not all(m.isfile() for m in members):
            raise ValueError('Unexpected files in released layer archive')
        for member in members:
            with archive.extractfile(member) as stream, (output / member.name).open('xb') as target:
                shutil.copyfileobj(stream, target)


def unpack_stage(stage, output, names, metadata, asset):
    if stage in ('kernel', 'diagnostic-userspace'):
        unpack_tar(asset('kernel-bundle.tar' if stage == 'kernel' else DIAGNOSTICS), output, names)
    elif stage == 'compatibility-rootfs':
        (output / 'manifest.json').write_text(metadata['compatibility_rootfs_manifest'])
        with zipfile.ZipFile(asset('kernel-test.zip')) as bundle:
            with bundle.open('rootfs.squashfs') as stream, (output / 'rootfs.squashfs').open('xb') as target:
                shutil.copyfileobj(stream, target)
    else:
        for name in BUNDLE:
            shutil.copyfile(asset(name), output / name)


def restore(root, stage, metadata, asset):
    record = metadata['layers'][stage]
    base, suffix = stage_directory(root, stage, record['files'])
    base.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=base.parent) as directory:
        staged = Path(directory) / 'layer'
        output = staged / suffix
        output.mkdir(parents=True)
        names = {Path(name).name: checksum for name, checksum in record['files'].items()}
        unpack_stage(stage, output, names, metadata, asset)
        if {path.name: digest(path) for path in output.iterdir()} != names:
            raise ValueError(f'Released {stage} files differ from original build receipt')
        (staged / 'ci-provenance.json').write_text(json.dumps(record) + '\n')
        staged.rename(base)


def recover(root, stage, key):
    repository = os.environ.get('GITHUB_REPOSITORY')
    if not repository or not os.environ.get('GH_TOKEN') or stage not in LAYERS:
        return False
    cache = root / 'work/ci/released'
    cache.mkdir(parents=True, exist_ok=True)
    for release in inventory(repository, cache):
        assets = {item['name']: item for item in release['assets']}
        metadata_name = COMPAT_METADATA if release['tag_name'].startswith('compatibility-v') else METADATA
        if metadata_name not in assets or DIAGNOSTICS not in assets:
            continue  # Older releases lack input fingerprints for all reusable stages.
        tag = release['tag_name']
        revision = ancestor_revision(root, tag)
        if not revision:
            continue
        def asset(name):
            return download(repository, cache, assets[name])
        metadata = json.loads(asset(metadata_name).read_bytes())
        expected_tag = ('compatibility-v' + metadata['compatibility_version']
                        if metadata_name == COMPAT_METADATA else 'v' + metadata['platform_version'])
        if metadata['source_revision'] != revision or expected_tag != tag:
            raise ValueError(f'Release provenance differs from tag {tag}')
        if metadata['layers'][stage]['input_sha256'] == key:
            restore(root, stage, metadata, asset)
            print(f'{stage}: recovered original build from {tag}')
            return True
    return False
