"""Retain verified Platform assets when the Alpine base and kernel are unchanged."""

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
ALPINE = 'platform/rootfs/profiles/system/alpine.lock.json'
# The shared production kernel includes the embedded device trees and boot image.
KERNEL_PATHS = ['kernel/boot', 'kernel/build', 'kernel/configs/k2_defconfig', 'kernel/drivers',
                'kernel/dts', 'kernel/patches', 'shared/boot_image.py',
                ':(exclude)**/*.md', ':(exclude)**/tests/**', ':(exclude)**/test_*.py']


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def github_json(endpoint):
    return json.loads(subprocess.check_output(['gh', 'api', f'repos/{REPOSITORY}/{endpoint}']))


def releases():
    lines = subprocess.check_output(['gh', 'api', '--paginate',
                                     f'repos/{REPOSITORY}/releases?per_page=100',
                                     '--jq', '.[] | @json'], text=True)
    return [json.loads(line) for line in lines.splitlines()]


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


def alpine_base(source):
    lock = subprocess.check_output(['git', 'show', f'{source}:{ALPINE}'], cwd=ROOT)
    base = json.loads(lock)['base']
    match = re.fullmatch(r'alpine-minirootfs-([0-9]+\.[0-9]+\.[0-9]+)-armv7\.tar\.gz', base['file'])
    if not match or not DIGEST.fullmatch(base['sha256']):
        raise ValueError('Expected a versioned Alpine ARMv7 base archive and SHA-256')
    return match[1], base['sha256']


def platform_change(previous, current):
    previous = canonical_ancestor(previous, current)
    if previous is None:
        raise ValueError('Prior Platform source is not an ancestor of the selected release')
    paths = subprocess.check_output(['git', 'diff', '--name-only', '-z', '--no-renames',
                                     previous, current, '--', ALPINE, *KERNEL_PATHS], cwd=ROOT)
    if not paths:
        return None
    # The same lock also lists user-space APKs. They do not identify the Alpine base.
    changes = set(paths.rstrip(b'\0').split(b'\0'))
    if ALPINE.encode() in changes:
        before, original = alpine_base(previous)
        after, candidate = alpine_base(current)
        if before != after:
            return 'major' if before.split('.')[:2] != after.split('.')[:2] else 'patch'
        if original != candidate:
            raise ValueError('The same Alpine version cannot have two base archive digests')
        changes.remove(ALPINE.encode())
    return 'patch' if changes else None


def platform_base(args):
    if not args.previous_version or not args.previous_source:
        return args.base_version
    if not SHA.fullmatch(args.previous_source):
        raise ValueError('Expected the previous Platform source SHA')
    change = platform_change(args.previous_source, args.source_sha)
    major, minor, patch = map(int, args.previous_version.split('.'))
    if change == 'major':
        return f'{major + 1}.0.0'
    if change or (args.previous_kernel and args.kernel_version != args.previous_kernel):
        return f'{major}.{minor}.{patch + 1}'
    return args.previous_version


def validate_manifest(manifest, tag):
    if (manifest.get('schema') != 1 or manifest.get('platform_version') != tag.removeprefix('v')
            or not SHA.fullmatch(manifest.get('source_revision', ''))
            or set(manifest.get('files', {})) != PAYLOADS):
        raise ValueError('Prior Platform distribution manifest identity is invalid')
    tagged = subprocess.check_output(['git', 'rev-parse', tag + '^{commit}'], cwd=ROOT, text=True).strip()
    if tagged != manifest['source_revision']:
        raise ValueError('Prior Platform manifest source differs from its canonical release tag')
    expected = dict(manifest['files'])
    compatibility = manifest['compatibility_check']['files']
    for name in COMPAT:
        expected[name] = compatibility['compatibility-check/artifacts/compatibility-bundle/' + name]
    if any(not isinstance(value, str) or not DIGEST.fullmatch(value) for value in expected.values()):
        raise ValueError('Prior Platform manifest has invalid payload digests')
    return expected


def kernel_baselines(current, platform_tag):
    """Track both the newest shipped kernel and the selected Platform's kernel."""
    version_pattern = r'(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}'
    best = None
    selected = ''
    for record in releases():
        tag = record['tag_name']
        if not re.fullmatch(r'v' + version_pattern + r'(?:-(?:alpha|beta)\.[1-9][0-9]*)?', tag):
            continue
        if record['draft'] and not record['prerelease']:
            continue
        assets = [asset for asset in record['assets'] if asset['name'] == 'distribution-assets.json']
        if not assets:
            continue
        if len(assets) != 1 or not 0 < assets[0]['size'] <= 4 * 1024 * 1024:
            raise ValueError('Expected one bounded Platform distribution manifest')
        resolved = subprocess.run(['git', 'rev-parse', '--verify', 'refs/tags/' + tag + '^{commit}'],
                                  cwd=ROOT, capture_output=True, text=True)
        if not record['draft']:
            resolved.check_returncode()
        source = record['target_commitish'] if record['draft'] else resolved.stdout.strip()
        if not SHA.fullmatch(source) or (resolved.returncode == 0 and resolved.stdout.strip() != source):
            raise ValueError('Platform release does not identify an exact source')
        ancestor = subprocess.run(['git', 'merge-base', '--is-ancestor', source, current], cwd=ROOT)
        if ancestor.returncode == 1:
            continue
        # A draft from a branch absent from this checkout is outside its history.
        if ancestor.returncode != 0 and record['draft']:
            if subprocess.run(['git', 'cat-file', '-e', source + '^{commit}'], cwd=ROOT,
                              capture_output=True).returncode:
                continue
        ancestor.check_returncode()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'distribution-assets.json'
            download(assets[0], path)
            manifest = json.loads(path.read_text())
        version = manifest.get('kernel_version', '')
        if (manifest.get('schema') != 1 or manifest.get('source_revision') != source
                or manifest.get('platform_version') != tag[1:]
                or not re.fullmatch(version_pattern, version)):
            raise ValueError('Platform manifest does not match its kernel release identity')
        if tag == platform_tag:
            selected = version
        key = tuple(map(int, version.split('.')))
        if best is None or key > best[0] or (
                key == best[0] and subprocess.run(
                    ['git', 'merge-base', '--is-ancestor', best[2], source], cwd=ROOT).returncode == 0):
            best = (key, version, source)
    return (*best[1:], selected) if best else ('', '', '')


def restore(record, current, destination, kernel_version=""):
    assets = {asset['name']: asset for asset in record['assets']}
    if len(assets) != len(record['assets']) or 'distribution-assets.json' not in assets:
        raise ValueError('Prior Platform release has an ambiguous asset inventory')
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        folder = Path(directory)
        download(assets['distribution-assets.json'], folder / 'distribution-assets.json')
        manifest = json.loads((folder / 'distribution-assets.json').read_text())
        expected = validate_manifest(manifest, record['tag_name'])
        if kernel_version and manifest.get('kernel_version') != kernel_version:
            return False
        if platform_change(manifest['source_revision'], current):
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


def select(base, channel, current, destination, kernel_version=""):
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
        if match and channel == 'stable' and (record['draft'] or record['prerelease']):
            raise ValueError('Stable Platform version is reserved. Resume its finalization or prepare a new Platform version')
        if match and record['prerelease'] == (channel != 'stable'):
            matches.append((int(match[1]) if channel != 'stable' else 0, record))
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not matches:
        if channel == 'stable':
            tagged = subprocess.run(['git', 'show-ref', '--verify', '--quiet', 'refs/tags/v' + base], cwd=ROOT)
            if tagged.returncode == 0:
                raise ValueError('Stable Platform tag exists without a verified release. Prepare a new Platform version')
            if tagged.returncode != 1:
                tagged.check_returncode()
        return ''
    if channel == 'stable' and len(matches) != 1:
        raise ValueError('Multiple releases use the selected stable Platform version')
    _, record = max(matches, key=lambda row: row[0])
    if restore(record, current, destination, kernel_version):
        return record['tag_name'].removeprefix('v')
    if channel == 'stable':
        raise ValueError('Stable Platform inputs changed. Prepare a new Platform version before building')
    return ''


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
    parser.add_argument('--mode', choices=('reuse', 'plan', 'kernel', 'version', 'paths'), default='reuse')
    parser.add_argument('--kernel-version', default='')
    parser.add_argument('--platform-tag', default='')
    parser.add_argument('--previous-version', default='')
    parser.add_argument('--previous-source', default='')
    parser.add_argument('--previous-kernel', default='')
    parser.add_argument('--base-version', default='')
    parser.add_argument('--channel', choices=('alpha', 'beta', 'stable'), default='beta')
    parser.add_argument('--source-sha', required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if not SHA.fullmatch(args.source_sha):
        raise ValueError('Expected the canonical source SHA')
    if args.mode == 'version':
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            output.write(f'version={platform_base(args)}\n')
        return
    if args.mode == 'kernel':
        version, source, selected = kernel_baselines(args.source_sha, args.platform_tag)
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            output.write(f'version={version}\nsource={source}\n')
            output.write(f'platform-kernel={selected}\n')
        return
    if args.mode == 'paths':
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            output.write('paths=' + ' '.join(KERNEL_PATHS) + '\n')
            output.write(f'alpine={ALPINE}\n')
        return
    if args.output is None:
        parser.error('--output is required for Platform planning and reuse')
    if args.mode == 'plan':
        planned = approved_plan(args.previous_version, args.source_sha, args.output)
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            output.write('planned-version=' + planned + '\n')
        return
    version = select(args.base_version, args.channel, args.source_sha, args.output, args.kernel_version)
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        output.write('version=' + version + '\n')
        output.write('release-required=' + str(not bool(version)).lower() + '\n')


if __name__ == '__main__':
    main()
