# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Prepare a qualified checker against an already published stable kernel."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
BUILD = runpy.run_path(str(ROOT / 'platform/build/build-artifacts.py'))
layers = BUILD['released_layers']
git = BUILD['git']
REPO = 'carmanspb/k2-unlocked-platform'
PREFIX = 'compatibility-v'
RECEIPT = 'checker-release.json'
VERSION = r'[0-9]+\.[0-9]+\.[0-9]+'
INPUTS = ('compatibility-check', 'shared', 'platform/build/build-diagnostics.sh',
          'platform/update/boot-selection', ':(exclude)compatibility-check/developer/**',
          ':(exclude)compatibility-check/installer/confirmed-hardware.json',
          ':(exclude)**/*.md', ':(exclude)**/tests/**')


def latest(releases, prefix):
    eligible = (r for r in releases if not r['draft'] and not r['prerelease']
                and re.fullmatch(prefix + VERSION, r['tag_name']))
    return max(eligible, key=lambda r: r['published_at'], default=None)


def asset(release, name, cache):
    item, = [a for a in release['assets'] if a['name'] == name and a['state'] == 'uploaded']
    return layers.download(REPO, cache, item)


def fingerprint(kernel):
    tree = git('ls-files', '--stage', '--', *INPUTS)
    return hashlib.sha256(json.dumps([tree, kernel], sort_keys=True).encode()).hexdigest()


def next_tag(version, previous, key, baseline):
    if previous and previous['input_sha256'] == key:
        return None
    if not re.fullmatch(VERSION, version):
        raise ValueError('Expected a stable checker version')
    proposed = tuple(map(int, version.split('.')))
    if baseline:
        major, minor, patch = map(int, baseline.split('.'))
        proposed = max(proposed, (major, minor, patch + 1))
    return PREFIX + '.'.join(map(str, proposed))


def build(work, platform, metadata, output, tag):
    def fetch(name):
        return asset(platform, name, work)

    archive = fetch('kernel-bundle.tar')
    if layers.digest(archive) != metadata['files']['kernel-bundle.tar']:
        raise ValueError('Released kernel archive differs from Platform manifest')
    layers.restore(work, 'kernel', metadata, fetch)
    kernel, = [path for path in (work / 'kernel/artifacts').iterdir() if path.is_dir()]
    if not kernel.name.endswith('-k2unlocked-' + metadata['kernel_version']):
        raise ValueError('Kernel version differs from Platform manifest')
    diagnostic = work / 'compatibility-check/artifacts/diagnostic-userspace'
    if git('diff', '--name-only', metadata['source_revision'], 'HEAD', '--',
           *BUILD['SOURCES']['diagnostic-userspace']):
        subprocess.run(['bash', 'platform/build/build-diagnostics.sh', diagnostic], check=True)
    else:
        layers.restore(work, 'diagnostic-userspace', metadata, fetch)
    scripts = ROOT / 'compatibility-check/build'
    trial = work / 'trial'
    subprocess.run([sys.executable, scripts / 'build-shared-trial-rootfs.py', '--kernel', kernel,
                    '--userspace', diagnostic, '--output', trial], check=True)
    subprocess.run([sys.executable, scripts / 'release-package.py', '--kernel', kernel,
                    '--trial-rootfs', trial, '--output', output, '--release', tag], check=True)
    BUILD['verify_compatibility_bundle'](output, tag)


def prepare(work, output, version, expected):
    releases = runpy.run_path(str(Path(__file__).with_name('platform-release-baseline.py')))['releases']()
    platform = latest(releases, 'v')
    if not platform or (expected and platform['tag_name'] != expected):
        raise ValueError('Latest stable Platform differs from selected release')
    metadata = json.loads(asset(platform, layers.METADATA, work).read_bytes())
    if (platform['tag_name'] != 'v' + metadata['platform_version'] or
            git('rev-parse', platform['tag_name'] + '^{commit}') != metadata['source_revision']):
        raise ValueError('Platform manifest does not match the published tag')
    kernel = metadata['layers']['kernel']['files']
    key = fingerprint(kernel)
    prior = latest(releases, PREFIX)
    previous = None
    if prior:
        previous = json.loads(asset(prior, RECEIPT, work).read_bytes())
        if (previous['tag'] != prior['tag_name'] or
                previous['source'] != git('rev-parse', prior['tag_name'] + '^{commit}')):
            raise ValueError('Checker receipt differs from published tag')
        remote = {a['name']: a['digest'] for a in prior['assets'] if a['state'] == 'uploaded'}
        for name in layers.BUNDLE:
            if remote.get(name) != 'sha256:' + previous['files'][name]:
                raise ValueError('Incomplete or altered checker release')
    tags = git('tag', '--list', PREFIX + '*', '--sort=-version:refname').splitlines()
    baseline = next((t[len(PREFIX):] for t in tags if re.fullmatch(PREFIX + VERSION, t)), None)
    tag = next_tag(version, previous, key, baseline)
    if not tag:
        print('Reusing', prior['tag_name'])
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    build(work, platform, metadata, output, tag)
    receipt = dict(tag=tag, source=git('rev-parse', 'HEAD'), input_sha256=key,
                   platform=platform['tag_name'], kernel_version=metadata['kernel_version'],
                   kernel_files=kernel, files={name: layers.digest(output / name) for name in layers.BUNDLE})
    (output / RECEIPT).write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')
    print('Verified', tag, 'with kernel', metadata['kernel_version'])


def verify_upload(directory, remote):
    expected = {p.name: 'sha256:' + layers.digest(p) for p in directory.iterdir()}
    actual = {a['name']: a.get('digest') for a in remote['assets'] if a['state'] == 'uploaded'}
    receipt = json.loads((directory / RECEIPT).read_text())
    if (not remote['draft'] or remote['prerelease'] or remote['tag_name'] != receipt['tag'] or
            remote['target_commitish'] != receipt['source'] or expected != actual):
        raise ValueError('Uploaded draft differs from verified checker')


if __name__ == '__main__':
    if sys.argv[1:2] == ['--verify-upload']:
        verify_upload(Path(sys.argv[2]), json.load(sys.stdin))
        sys.exit(0)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', required=True)
    parser.add_argument('--platform')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        prepare(Path(folder), args.output, args.version, args.platform)
