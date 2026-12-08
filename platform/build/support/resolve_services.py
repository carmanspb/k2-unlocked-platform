# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Resolve immutable Platform Services inputs from GitHub."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile
from urllib.parse import quote

from rootfs_layers import digest, release_version

REPOSITORY = 'carmanspb/k2-unlocked-platform-services'
ARTIFACT = 'k2-platform-services-linux-armv7'
PACKAGE = ARTIFACT + '.tar.gz'
LOCK = Path(__file__).resolve().parents[2] / 'rootfs/profiles/system/platform-services.lock.json'


def api(endpoint):
    return json.loads(subprocess.check_output(['gh', 'api', f'repos/{REPOSITORY}/{endpoint}']))


def download(endpoint, destination, expected):
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', expected or ''):
        raise ValueError('Platform Services download has no verified SHA-256')
    with destination.open('xb') as stream:
        accept = 'application/octet-stream' if endpoint.startswith('releases/assets/') else 'application/vnd.github+json'
        subprocess.run(['gh', 'api', '-H', f'Accept: {accept}',
                        f'repos/{REPOSITORY}/{endpoint}'], stdout=stream, check=True)
    if 'sha256:' + digest(destination) != expected:
        raise ValueError('Platform Services download checksum differs')


def development(destination):
    lock = json.loads(LOCK.read_text())
    run = api(f"actions/runs/{lock['run_id']}")
    if (run['head_sha'] != lock['revision'] or run['conclusion'] != 'success' or
            run['path'] != '.github/workflows/ci.yml'):
        raise ValueError('Locked Platform Services CI run does not match the selected revision')
    artifacts = api(f"actions/runs/{run['id']}/artifacts")['artifacts']
    matches = [item for item in artifacts if item['name'] == ARTIFACT and not item['expired']]
    if len(matches) != 1:
        raise ValueError('Locked Platform Services package is unavailable')
    record = development_package(run, matches[0], destination)
    if digest(destination) != lock['sha256']:
        raise ValueError('Locked Platform Services package checksum differs')
    return record


def development_package(run, artifact, destination):
    with tempfile.TemporaryDirectory() as directory:
        archive = Path(directory) / 'artifact.zip'
        download(f"actions/artifacts/{artifact['id']}/zip", archive, artifact['digest'])
        with zipfile.ZipFile(archive) as bundle:
            if bundle.namelist().count(PACKAGE) != 1:
                raise ValueError('Expected one Platform Services package')
            with bundle.open(PACKAGE) as source, destination.open('xb') as target:
                shutil.copyfileobj(source, target)
    return {'channel': 'development', 'repository': REPOSITORY,
            'source_revision': run['head_sha'], 'run_id': run['id'],
            'artifact_id': artifact['id'], 'artifact_digest': artifact['digest']}


def published_releases():
    page = 1
    while True:
        releases = api(f'releases?per_page=100&page={page}')
        yield from releases
        if len(releases) < 100:
            return
        page += 1


def eligible_release(record, allow_prerelease):
    return (record.get('draft') is False and bool(record.get('published_at')) and
            type(record.get('prerelease')) is bool and
            (allow_prerelease or not record['prerelease']))


def select_release(version):
    allow_prerelease = '-' in version
    candidates = [record for record in published_releases() if eligible_release(record, allow_prerelease)]
    if not candidates:
        kind = 'published' if allow_prerelease else 'published stable'
        raise ValueError(f'No {kind} Platform Services release; publish one first')
    return max(candidates, key=lambda item: (item['published_at'], item['id']))


def published(destination, version):
    release = select_release(version)
    matches = [asset for asset in release['assets'] if asset['name'] == PACKAGE]
    if len(matches) != 1:
        raise ValueError('Latest eligible Platform Services release lacks the ARMv7 package')
    asset = matches[0]
    download(f"releases/assets/{asset['id']}", destination, asset['digest'])
    revision = api('commits/' + quote(release['tag_name'], safe=''))['sha']
    return {'channel': 'release', 'repository': REPOSITORY, 'release_id': release['id'],
            'source_revision': revision, 'tag': release['tag_name'], 'asset_id': asset['id'],
            'asset_digest': asset['digest'], 'prerelease': release['prerelease'],
            'published_at': release['published_at']}


def resolve(channel, directory):
    directory.mkdir(parents=True, exist_ok=True)
    package = directory / PACKAGE
    metadata = directory / 'resolved.json'
    if package.exists() or metadata.exists():
        raise ValueError('Use a fresh Platform Services resolution directory')
    if channel == 'release':
        record = published(package, release_version())
    elif channel == 'development':
        record = development(package)
    else:
        raise ValueError('Unknown Platform Services dependency channel')
    record = dict(record, sha256=digest(package))
    metadata.write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')
