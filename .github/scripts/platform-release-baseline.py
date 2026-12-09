"""Retain verified Platform assets when the complete build inputs are unchanged."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.release-tools/scripts'))
REPOSITORY = 'carmanspb/k2-unlocked-platform'
COMPAT = ('kernel-test.py', 'kernel-test.zip', 'kernel-test.zip.sha256')
PAYLOADS = {'rootfs.tar', 'kernel-bundle.tar', 'platform-tools.tar'}
SHA = re.compile('[0-9a-f]{40}')
DIGEST = re.compile('[0-9a-f]{64}')
PATHS = ['kernel', 'platform', 'shared', 'compatibility-check/runtime/stock-boot-template',
         'compatibility-check/support/prepare-diagnostic.py',
         ':(exclude)**/*.md', ':(exclude)**/tests/**', ':(exclude)**/test_*.py',
         ':(exclude)kernel/VERSION']


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def github_json(endpoint):
    return json.loads(subprocess.check_output(['gh', 'api', f'repos/{REPOSITORY}/{endpoint}']))


def releases():
    pages = json.loads(subprocess.check_output(['gh', 'api', '--paginate', '--slurp',
                                              f'repos/{REPOSITORY}/releases?per_page=100']))
    return [record for page in pages for record in page]


def download(asset, destination):
    expected = (asset.get('digest') or '').removeprefix('sha256:')
    if not DIGEST.fullmatch(expected):
        raise ValueError('Prior Platform assets require recorded SHA-256 digests')
    with destination.open('xb') as output:
        subprocess.run(['gh', 'api', '-H', 'Accept: application/octet-stream',
                        f"repos/{REPOSITORY}/releases/assets/{asset['id']}"], stdout=output, check=True)
    if digest(destination) != expected:
        raise ValueError('Prior Platform release asset checksum mismatch')


def canonical_ancestor(previous, current):
    result = subprocess.run(['git', 'merge-base', '--is-ancestor', previous, current], cwd=ROOT)
    if result.returncode == 1:
        import candidate_sources
        try:
            previous = candidate_sources.stable_source(REPOSITORY, previous)
        except ValueError:
            return None
        result = subprocess.run(['git', 'merge-base', '--is-ancestor', previous, current], cwd=ROOT)
    if result.returncode == 1:
        return None
    result.check_returncode()
    return previous


def unchanged(previous, current):
    previous = canonical_ancestor(previous, current)
    if previous is None:
        raise ValueError('Prior Platform source is not an ancestor of the selected release')
    compared = subprocess.run(['git', 'diff', '--quiet', previous, current, '--', *PATHS], cwd=ROOT)
    if compared.returncode not in (0, 1):
        compared.check_returncode()
    return compared.returncode == 0


def legacy_prerelease(manifest, record):
    """Recognize only the published pre-migration manifest; never reuse its assets."""
    if record['draft'] or not record['prerelease']:
        return False
    if set(manifest) != {'schema', 'platform_version', 'source_revision', 'files'}:
        return False
    if (manifest['schema'] != 1 or manifest['platform_version'] != record['tag_name'].removeprefix('v')
            or not SHA.fullmatch(manifest['source_revision'])
            or set(manifest['files']) != PAYLOADS
            or any(not DIGEST.fullmatch(value) for value in manifest['files'].values())):
        raise ValueError('Invalid legacy Platform prerelease manifest')
    return True


def validate_manifest(manifest, tag):
    if (manifest.get('schema') != 1 or manifest.get('platform_version') != tag.removeprefix('v')
            or not SHA.fullmatch(manifest.get('source_revision', ''))
            or set(manifest.get('files', {})) != PAYLOADS):
        raise ValueError('Prior Platform distribution manifest identity is invalid')
    tagged = subprocess.check_output(['git', 'rev-parse', tag + '^{commit}'], cwd=ROOT, text=True).strip()
    if tagged != manifest['source_revision']:
        raise ValueError('Prior Platform manifest source differs from its canonical release tag')
    expected = dict(manifest['files'])
    compatibility = manifest.get('compatibility_check', {}).get('files', {})
    if not all('compatibility-check/artifacts/compatibility-bundle/' + name in compatibility for name in COMPAT):
        raise ValueError('Prior Platform manifest lacks verified Compatibility Check identities')
    for name in COMPAT:
        expected[name] = compatibility['compatibility-check/artifacts/compatibility-bundle/' + name]
    if any(not isinstance(value, str) or not DIGEST.fullmatch(value) for value in expected.values()):
        raise ValueError('Prior Platform manifest has invalid payload digests')
    return expected


def restore(record, current, destination):
    assets = {asset['name']: asset for asset in record['assets']}
    if len(assets) != len(record['assets']) or 'distribution-assets.json' not in assets:
        raise ValueError('Prior Platform release has an ambiguous asset inventory')
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        folder = Path(directory)
        download(assets['distribution-assets.json'], folder / 'distribution-assets.json')
        manifest = json.loads((folder / 'distribution-assets.json').read_text())
        if legacy_prerelease(manifest, record):
            print(f"Retaining historical prerelease {record['tag_name']}; preparing new verified assets")
            return False
        expected = validate_manifest(manifest, record['tag_name'])
        if not unchanged(manifest['source_revision'], current):
            return False
        inventory = PAYLOADS | set(COMPAT) | {'distribution-assets.json'}
        if 'layers' in manifest:
            inventory.add('diagnostic-userspace.tar.gz')
        if set(assets) != inventory:
            raise ValueError('Prior Platform release has incomplete or unexpected assets')
        for name in sorted(inventory - {'distribution-assets.json'}):
            download(assets[name], folder / name)
            if name in expected and digest(folder / name) != expected[name]:
                raise ValueError('Prior Platform payload differs from its full manifest')
        manifest.update(release_required=False, prepared_from={
            'release_tag': record['tag_name'], 'source_revision': manifest['source_revision'],
            'manifest_sha256': digest(folder / 'distribution-assets.json')}, source_revision=current)
        (folder / 'distribution-assets.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
        folder.rename(destination)
    return True


def select(base, channel, current, destination):
    if not re.fullmatch(r'(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}', base):
        raise ValueError('Configure the initial Platform version or a stable baseline')
    suffix = '' if channel == 'stable' else rf'-{channel}\.([1-9][0-9]*)'
    if channel not in {'alpha', 'beta', 'stable'} or not SHA.fullmatch(current):
        raise ValueError('Expected an exact source and supported release channel')
    pattern = re.compile(rf'v{re.escape(base)}{suffix}')
    records = releases()
    matches = []
    for record in records:
        match = pattern.fullmatch(record['tag_name'])
        if match and record['prerelease'] == (channel != 'stable') and not (channel == 'stable' and record['draft']):
            matches.append((int(match[1]) if channel != 'stable' else 0, record))
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not matches:
        return ''
    _, record = max(matches, key=lambda row: row[0])
    return record['tag_name'].removeprefix('v') if restore(record, current, destination) else ''


def approved_plan(previous, current, destination):
    previous_major = int(previous.split('.')[0]) if previous else -1
    pattern = re.compile(r'v((0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2})(?:-(?:alpha|beta)\.[1-9][0-9]*)?')
    choices = [(match[1], record) for record in releases() if (match := pattern.fullmatch(record['tag_name']))
               and int(match[1].split('.')[0]) > previous_major]
    destination.mkdir(parents=True, exist_ok=True)
    for base, record in sorted(choices, key=lambda row: tuple(map(int, row[0].split('.'))), reverse=True):
        assets = {asset['name']: asset for asset in record['assets']}
        if 'distribution-assets.json' not in assets:
            continue
        if len(assets) != len(record['assets']):
            raise ValueError('Approved Platform plan requires one full distribution manifest')
        with tempfile.TemporaryDirectory(dir=destination) as directory:
            manifest_path = Path(directory) / 'distribution-assets.json'
            download(assets['distribution-assets.json'], manifest_path)
            manifest = json.loads(manifest_path.read_text())
            if legacy_prerelease(manifest, record):
                continue
            expected = validate_manifest(manifest, record['tag_name'])
            if canonical_ancestor(manifest['source_revision'], current) is None:
                continue
            inventory = PAYLOADS | set(COMPAT) | {'distribution-assets.json'}
            if 'layers' in manifest:
                inventory.add('diagnostic-userspace.tar.gz')
            if (set(assets) != inventory
                    or any(not DIGEST.fullmatch((asset.get('digest') or '').removeprefix('sha256:'))
                           for asset in assets.values())
                    or any(assets[name].get('digest') != 'sha256:' + value
                                              for name, value in expected.items())):
                raise ValueError('Approved Platform plan assets differ from its full manifest')
            return base
    return ''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('reuse', 'plan'), default='reuse')
    parser.add_argument('--previous-version', default='')
    parser.add_argument('--base-version', default='')
    parser.add_argument('--channel', choices=('alpha', 'beta', 'stable'), required=True)
    parser.add_argument('--source-sha', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if not SHA.fullmatch(args.source_sha):
        raise ValueError('Expected the canonical source SHA')
    if args.mode == 'plan':
        planned = approved_plan(args.previous_version, args.source_sha, args.output)
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            output.write('planned-version=' + planned + '\n')
        return
    version = select(args.base_version, args.channel, args.source_sha, args.output)
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        output.write('version=' + version + '\n')
        output.write('release-required=' + str(not bool(version)).lower() + '\n')


if __name__ == '__main__':
    main()
