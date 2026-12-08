"""Prepare and publish an independent, verified Compatibility Check release."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'platform/build/support'))
from rootfs_layers import digest

PREFIX = 'compatibility-v'
VERSION = re.compile(r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}(?:-(?:alpha|beta)\.[1-9][0-9]*)?')
ASSETS = ('kernel-test.py', 'kernel-test.zip', 'kernel-test.zip.sha256',
          'kernel-bundle.tar', 'diagnostic-userspace.tar.gz')
METADATA = 'compatibility-assets.json'
PATHS = ('kernel', 'compatibility-check', 'shared', 'platform/build/build-diagnostics.sh',
         'platform/build/build-kernel.sh', 'platform/update/boot-selection',
         ':(exclude)**/*.md', ':(exclude)**/tests/**', ':(exclude)kernel/VERSION')


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()


def releases():
    pages = subprocess.check_output(['gh', 'api', '--paginate', '--slurp',
                                     f'repos/{os.environ["GITHUB_REPOSITORY"]}/releases?per_page=100'])
    return [record for page in json.loads(pages) for record in page]


def unchanged(previous, current):
    ancestor = subprocess.run(['git', 'merge-base', '--is-ancestor', previous, current], cwd=ROOT)
    if ancestor.returncode == 1:
        return False
    ancestor.check_returncode()
    result = subprocess.run(['git', 'diff', '--quiet', previous, current, '--', *PATHS], cwd=ROOT)
    if result.returncode not in (0, 1):
        result.check_returncode()
    return result.returncode == 0


def existing_version(base, channel, source, records):
    suffix = '' if channel == 'stable' else rf'-{channel}\.([1-9][0-9]*)'
    pattern = re.compile(PREFIX + re.escape(base) + suffix)
    matches = [(int(match[1]) if channel != 'stable' else 0, row)
               for row in records if (match := pattern.fullmatch(row['tag_name']))
               and row['prerelease'] == (channel != 'stable') and row['draft'] == (channel != 'stable')]
    if not matches:
        return ''
    record = max(matches, key=lambda item: item[0])[1]
    previous = record['target_commitish'] if record['draft'] else git('rev-parse', record['tag_name'] + '^{commit}')
    if not re.fullmatch('[0-9a-f]{40}', previous):
        raise ValueError('Expected an exact Compatibility Check release source')
    names = {asset['name'] for asset in record['assets']}
    if names != set(ASSETS) | {METADATA}:
        raise ValueError('Existing Compatibility Check release has incomplete assets')
    return record['tag_name'].removeprefix(PREFIX) if unchanged(previous, source) else ''


def stage_assets(source, destination, manifest, version):
    if not VERSION.fullmatch(version):
        raise ValueError('Invalid Compatibility Check version')
    destination.mkdir(parents=True)
    for name in ASSETS:
        shutil.copyfile(source / name, destination / name)
    selected = {key: manifest[key] for key in ('source_revision', 'kernel_version', 'layers',
                                                'compatibility_rootfs_manifest')}
    selected.update(schema=1, compatibility_version=version,
                    files={name: digest(destination / name) for name in ASSETS})
    (destination / METADATA).write_text(json.dumps(selected, indent=2, sort_keys=True) + '\n')


def validate_assets(directory, version, source):
    metadata = json.loads((directory / METADATA).read_text())
    if (metadata.get('schema') != 1 or metadata.get('compatibility_version') != version
            or metadata.get('source_revision') != source or set(metadata.get('files', {})) != set(ASSETS)
            or any(digest(directory / name) != expected for name, expected in metadata['files'].items())):
        raise ValueError('Compatibility Check release assets differ from the selected identity')
    return metadata


def publish(directory, version, source, notes):
    validate_assets(directory, version, source)
    tag = PREFIX + version
    repository = os.environ['GITHUB_REPOSITORY']
    prerelease = '-' in version
    records = [row for row in releases() if row['tag_name'] == tag]
    if len(records) > 1:
        raise ValueError('Multiple releases have the selected tag')
    expected = {name: 'sha256:' + digest(directory / name) for name in (*ASSETS, METADATA)}
    if records:
        record = records[0]
        previous = record['target_commitish'] if record['draft'] else git('rev-parse', tag + '^{commit}')
        remote = {a['name']: a.get('digest') for a in record['assets']}
        if previous != source or remote != expected or record['prerelease'] != prerelease:
            raise ValueError('Existing Compatibility Check release differs; refusing to overwrite it')
    else:
        command = ['gh', 'release', 'create', tag, '--repo', repository, '--target', source,
                   '--title', 'Compatibility Check ' + version, '--draft', '--latest=false', '--notes-file', str(notes)]
        if prerelease:
            command.append('--prerelease')
        subprocess.run([*command, *(str(directory / name) for name in (*ASSETS, METADATA))], check=True)
        record, = [row for row in releases() if row['tag_name'] == tag]
        if {a['name']: a.get('digest') for a in record['assets']} != expected:
            raise ValueError('Uploaded Compatibility Check assets differ')
    if not prerelease and record['draft']:
        subprocess.run(['gh', 'release', 'edit', tag, '--repo', repository, '--draft=false', '--latest=false'], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    select = sub.add_parser('select')
    select.add_argument('base')
    select.add_argument('channel', choices=('alpha', 'beta', 'stable'))
    select.add_argument('source')
    stage = sub.add_parser('stage')
    stage.add_argument('destination', type=Path)
    stage.add_argument('version')
    publication = sub.add_parser('publish')
    publication.add_argument('directory', type=Path)
    publication.add_argument('version')
    publication.add_argument('source')
    publication.add_argument('notes', type=Path)
    args = parser.parse_args()
    if args.command == 'select':
        print(existing_version(args.base, args.channel, args.source, releases()))
    elif args.command == 'stage':
        import importlib.util
        spec = importlib.util.spec_from_file_location('platform_artifacts', ROOT / 'platform/build/build-artifacts.py')
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        build.compatibility_assets(args.destination, args.version)
    else:
        publish(args.directory, args.version, args.source, args.notes)


if __name__ == '__main__':
    main()
