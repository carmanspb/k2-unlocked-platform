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

from rootfs_layers import digest

REPOSITORY = 'carmanspb/k2-unlocked-platform-services'
ARTIFACT = 'k2-platform-services-linux-armv7'
PACKAGE = ARTIFACT + '.tar.gz'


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
    runs = api('actions/runs?branch=main&status=success&event=push&per_page=30')['workflow_runs']
    for run in runs:
        if run['path'] != '.github/workflows/ci.yml':
            continue
        artifacts = api(f"actions/runs/{run['id']}/artifacts")['artifacts']
        matches = [item for item in artifacts if item['name'] == ARTIFACT and not item['expired']]
        if len(matches) == 1:
            return development_package(run, matches[0], destination)
    raise ValueError('No successful main Platform Services package is available')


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


def stable(destination):
    try:
        release = api('releases/latest')
    except subprocess.CalledProcessError as error:
        raise ValueError('No accessible stable Platform Services release; publish one first') from error
    if release['draft'] or release['prerelease']:
        raise ValueError('Expected a published stable Platform Services release')
    matches = [asset for asset in release['assets'] if asset['name'] == PACKAGE]
    if len(matches) != 1:
        raise ValueError('Latest stable Platform Services release lacks the ARMv7 package')
    asset = matches[0]
    download(f"releases/assets/{asset['id']}", destination, asset['digest'])
    revision = api('commits/' + quote(release['tag_name'], safe=''))['sha']
    return {'channel': 'stable', 'repository': REPOSITORY, 'release_id': release['id'],
            'source_revision': revision, 'tag': release['tag_name'], 'asset_id': asset['id'],
            'asset_digest': asset['digest']}


def resolve(channel, directory):
    directory.mkdir(parents=True, exist_ok=True)
    package = directory / PACKAGE
    metadata = directory / 'resolved.json'
    if package.exists() or metadata.exists():
        raise ValueError('Use a fresh Platform Services resolution directory')
    record = (stable if channel == 'stable' else development)(package)
    record = dict(record, sha256=digest(package))
    metadata.write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')
