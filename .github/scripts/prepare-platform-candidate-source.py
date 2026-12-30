"""Bind Platform distribution packaging to the selected and canonical release sources."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
RECEIPT = 'release-source.json'
MANIFEST = 'distribution-assets.json'
TOOL_PATHS = ('platform/build/build-slot-rootfs.py', 'platform/build/support',
              'platform/slot-trial', 'platform/update', 'compatibility-check/support/prepare-diagnostic.py',
              'compatibility-check/runtime/stock-boot-template', 'shared')


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def receipt(path, expected_release, expected_selected, channel):
    result = json.loads(path.read_text())
    expected = dict(schema_version=1, repository=os.environ['GITHUB_REPOSITORY'],
                    run_id=int(os.environ['GITHUB_RUN_ID']), channel=channel,
                    source_branch='main' if channel == 'stable' else 'develop',
                    source_commit=expected_release, selected_source_commit=expected_selected,
                    workflow_commit=os.environ['GITHUB_SHA'], workflow_ref='main')
    if (result != expected or os.environ['GITHUB_REF'] != 'refs/heads/main' or
            not all(re.fullmatch('[0-9a-f]{40}', x) for x in
                    (expected_release, expected_selected, expected['workflow_commit'])) or
            git('rev-parse', 'HEAD') != expected_selected or
            (channel == 'stable' and expected_selected != expected['workflow_commit']) or
            (channel != 'stable' and expected_selected != expected_release)):
        raise ValueError('Release source receipt differs from the expected workflow and checkout')
    return result


def canonicalize(directory, source, reused=False):
    manifest_path = directory / MANIFEST
    manifest = json.loads(manifest_path.read_text())
    selected, release = source['selected_source_commit'], source['source_commit']
    if manifest['source_revision'] != (release if reused else selected):
        raise ValueError('Distribution manifest differs from the actual prepared source')
    if not reused and release != selected:
        # The source action verified that only reviewed CI paths separate the
        # stable checkout from the canonical promotion. Independently verify
        # every distributed tooling path before using its canonical archive.
        if git('diff', '--name-only', release, selected, '--', *TOOL_PATHS):
            raise ValueError('Canonical and selected distribution tooling differ')
        tools = directory / 'platform-tools.tar'
        if manifest['files'][tools.name] != sha256(tools):
            raise ValueError('Selected distribution tooling archive differs from manifest')
        build = runpy.run_path(str(ROOT / 'platform/build/build-artifacts.py'))
        build['archive_distribution_tools'](tools, release)
        manifest['files'][tools.name] = sha256(tools)
        manifest['source_revision'] = release
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    return manifest


def attach(directory, path, source):
    manifest = json.loads((directory / MANIFEST).read_text())
    if manifest['source_revision'] != source['source_commit'] or (directory / RECEIPT).exists():
        raise ValueError('Candidate release identity differs from the verified source')
    shutil.copyfile(path, directory / RECEIPT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('canonicalize', 'attach', 'reuse'))
    parser.add_argument('--directory', required=True, type=Path)
    parser.add_argument('--receipt', required=True, type=Path)
    parser.add_argument('--release', required=True)
    parser.add_argument('--selected', required=True)
    parser.add_argument('--channel', choices=('alpha', 'beta', 'stable'), required=True)
    args = parser.parse_args()
    source = receipt(args.receipt, args.release, args.selected, args.channel)
    if args.mode != 'attach':
        canonicalize(args.directory, source, reused=args.mode == 'reuse')
    if args.mode != 'canonicalize':
        attach(args.directory, args.receipt, source)


if __name__ == '__main__':
    main()
