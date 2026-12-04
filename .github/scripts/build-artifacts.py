#!/usr/bin/env python3
"""Build, verify and collect reusable Platform layers for GitHub Actions."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'platform/build/support'))
from rootfs_layers import artifact_root, digest, read_rootfs, release_version
from service_package import LOCK, service_digest

WORK = ROOT / 'work/ci'
KERNEL = ROOT / 'kernel/artifacts'
CANDIDATE = WORK / 'candidate'
SERVICES_PACKAGE = WORK / 'platform-services/k2-platform-services-linux-armv7.tar.gz'
LINUX_LAYOUT = 'platform/build/support/linux_layout.py'
PROFILES = {'alpine': 'k2-alpine', 'linux-base': 'k2-linux-base', 'platform': 'k2-base-system'}
STAGES = ('kernel', *PROFILES, 'developer-boot')
PARENTS = {'linux-base': ('alpine',), 'platform': ('linux-base',), 'developer-boot': ('platform', 'kernel')}
TREE = 'platform/build/support/rootfs_tree.py'
DERIVE = 'platform/build/support/derive_rootfs.py'
LAYERS = 'platform/build/support/rootfs_layers.py'
IDENTITY = 'shared/build_identity.py'
PAIR = ('shared/pair_storage.py', 'shared/pair_transaction.py')
SOURCES = {
    'kernel': ('kernel/VERSION', 'kernel/build', 'kernel/boot', 'kernel/configs', 'kernel/drivers',
               'kernel/dts', 'kernel/patches', 'kernel/validate', 'kernel/tests/audit-shared-boot.py',
               'compatibility-check/support/prepare-diagnostic.py', 'shared/baseline.py', 'shared/boot_image.py',
               'shared/build_cache.py', IDENTITY, '.github/scripts/build-kernel.sh'),
    'alpine': ('platform/VERSION', 'platform/rootfs/profiles/system/alpine.lock.json',
               'platform/rootfs/profiles/system/python-inputs.lock.json',
               'platform/rootfs/profiles/system/python-build-apks.lock.json',
               'platform/build/build-alpine.py', 'platform/build/build-component-wheels.py',
               'platform/build/support/runtime_python.py', TREE, LAYERS, IDENTITY,
               'shared/build_cache.py', '.github/scripts/build-alpine.sh'),
    'linux-base': ('platform/build/build-linux-base.py', DERIVE, TREE, LINUX_LAYOUT, LAYERS),
    'platform': ('platform/build/build-platform.py', 'platform/build/support/platform_services.py',
                 'platform/services/openrc', 'platform/services/platform', 'platform/update',
                 'platform/rootfs/profiles/system/assets', 'platform/rootfs/profiles/system/native',
                 'platform/build/support/service_package.py', LOCK.relative_to(ROOT).as_posix(),
                 '.github/scripts/build-platform.sh', DERIVE, TREE, LINUX_LAYOUT, LAYERS, *PAIR),
    'developer-boot': ('platform/build/build-developer-boot.py', 'platform/slot-trial',
                       'platform/build/support/slot_rootfs.py', 'platform/build/support/slot-overlay-init.c',
                       'platform/services/platform/boot-selection', 'compatibility-check/build',
                       'compatibility-check/runtime/stock-boot-template', 'shared/baseline.py',
                       'shared/stock_helpers.py', LAYERS, *PAIR),
}


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, record):
    path.write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')


def kernel_directory():
    manifests = list(KERNEL.glob('*/manifest.json'))
    if len(manifests) != 1:
        raise ValueError('Expected exactly one shared kernel artifact directory')
    return manifests[0].parent


def location(stage):
    return KERNEL if stage == 'kernel' else artifact_root() / stage


def receipt(stage):
    return location(stage) / 'ci-provenance.json'


def fingerprint(stage):
    files = git('ls-files', '--', '.github/scripts/build-artifacts.py',
                '.github/scripts/host-tools.sh', *SOURCES[stage]).splitlines()
    record = {'stage': stage, 'runner': 'ubuntu-26.04-x64',
              'sources': {name: digest(ROOT / name) for name in files},
              'parents': {parent: read_json(receipt(parent))['files'] for parent in PARENTS.get(stage, ())}}
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


def outputs(stage):
    folder = location(stage)
    if stage in PROFILES:
        _, manifest = read_rootfs(folder, PROFILES[stage], release_version())
        parents = PARENTS.get(stage, ())
        if parents:
            parent = location(parents[0]) / 'rootfs.tar'
            expected = read_json(receipt(parents[0]))['files'][parent.relative_to(ROOT).as_posix()]
            if manifest.get('parent_rootfs_sha256') != expected:
                raise ValueError(f'{stage} parent rootfs differs')
        return [folder / 'rootfs.tar', folder / 'manifest.json']
    if stage == 'developer-boot':
        return [folder / f'k2-linux-base-trial-{release_version()}.zip']
    kernel = kernel_directory()
    manifest_path = kernel / 'manifest.json'
    manifest = read_json(manifest_path)
    names = {kernel.name + '.img', 'modules.tar', 'kernel.config'}
    if (manifest['model'] != 'shared' or manifest['profile'] != 'standard' or
            manifest['kernel_version'] != (ROOT / 'kernel/VERSION').read_text().strip() or
            manifest['boot_image'] != kernel.name + '.img' or manifest['module_release'] != kernel.name or
            manifest['contains_printer_identity'] is not False or set(manifest['files']) != names):
        raise ValueError('Unexpected shared kernel manifest')
    files = [kernel / name for name in sorted(names)]
    if any(digest(file) != manifest['files'][file.name] for file in files):
        raise ValueError('Kernel artifact checksum differs')
    return [*files, manifest_path]


def build(stage):
    scripts = ROOT / '.github/scripts'
    if stage == 'linux-base':
        command = [sys.executable, 'platform/build/build-linux-base.py']
    elif stage == 'developer-boot':
        subprocess.run(['bash', '-c', 'source .github/scripts/host-tools.sh; ensure_packages e2fsprogs libarchive13t64'],
                       cwd=ROOT, check=True)
        command = [sys.executable, 'platform/build/build-developer-boot.py', '--kernel', kernel_directory(),
                   '--services-package', SERVICES_PACKAGE]
    elif stage == 'platform':
        command = ['bash', scripts / 'build-platform.sh', SERVICES_PACKAGE]
    else:
        command = ['bash', scripts / f'build-{stage}.sh']
    if stage in ('platform', 'developer-boot'):
        service_digest(SERVICES_PACKAGE)
    subprocess.run(command, cwd=ROOT, check=True)


def reuse_candidate(stage, key):
    index = CANDIDATE / 'build-index.json'
    if not index.is_file():
        return False
    record = read_json(index)['artifacts'].get(stage)
    if record is None or record['input_sha256'] != key:
        return False
    for name, expected in record['files'].items():
        source, target = CANDIDATE / name, ROOT / name
        if (not source.resolve().is_relative_to(CANDIDATE) or
                not target.resolve().is_relative_to(location(stage)) or digest(source) != expected):
            raise ValueError(f'{stage} candidate artifact failed verification')
    for name in record['files']:
        target = ROOT / name
        target.parent.mkdir(parents=True, exist_ok=True)
        os.link(CANDIDATE / name, target)
    write_json(receipt(stage), record)
    return True


def ensure(stage):
    key = fingerprint(stage)
    record = receipt(stage)
    cached = record.exists() or reuse_candidate(stage, key)
    if not cached:
        build(stage)
    checksums = {path.relative_to(ROOT).as_posix(): digest(path) for path in outputs(stage)}
    if cached:
        metadata = read_json(record)
        if metadata.get('input_sha256') != key or metadata.get('files') != checksums:
            raise ValueError(f'{stage} cache failed provenance verification')
    else:
        write_json(record, {'input_sha256': key, 'files': checksums, 'source_revision': git('rev-parse', 'HEAD')})
    print(f'{stage}: {"verified cached artifact" if cached else "built and verified"}')


def build_identity():
    if not (ROOT / '.git').exists():
        return {'source_revision': None, 'build_label': 'exported'}
    return {'source_revision': git('rev-parse', 'HEAD'),
            'build_label': git('describe', '--match', 'v[0-9]*', '--tags', '--always', '--dirty')}


def bundle(destination):
    records = {}
    for stage in STAGES:
        metadata = read_json(receipt(stage))
        records[stage] = metadata
        for name in metadata['files']:
            path = ROOT / name
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            os.link(path, target)
    write_json(destination / 'build-index.json',
               {'schema': 1, **build_identity(), 'platform_version': release_version(), 'artifacts': records})


def release_assets(source, destination):
    index = read_json(source / 'build-index.json')
    version = release_version()
    if index['source_revision'] != git('rev-parse', 'HEAD') or index['platform_version'] != version:
        raise ValueError('Artifact run and release checkout do not match')
    destination.mkdir()
    for stage in STAGES:
        for name, sha256 in index['artifacts'][stage]['files'].items():
            path = source / name
            if not path.resolve().is_relative_to(source.resolve()) or digest(path) != sha256:
                raise ValueError(f'{stage} release artifact checksum differs')
    kernel = index['artifacts']['kernel']['files']
    names = (*kernel, f'platform/artifacts/{version}/platform/rootfs.tar',
             f'platform/artifacts/{version}/platform/manifest.json',
             f'platform/artifacts/{version}/developer-boot/k2-linux-base-trial-{version}.zip')
    for name in names:
        path = Path(name)
        prefix = 'kernel-' if path.name == 'manifest.json' and name in kernel else ''
        shutil.copyfile(source / path, destination / (prefix + path.name))
    shutil.copyfile(source / 'build-index.json', destination / 'build-index.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('cache', 'ensure'):
        commands.add_parser(name).add_argument('stage', choices=STAGES)
    commands.add_parser('bundle').add_argument('destination', type=Path)
    commands.add_parser('identity')
    commands.add_parser('validate-release').add_argument('version')
    assets = commands.add_parser('release-assets')
    assets.add_argument('source', type=Path)
    assets.add_argument('destination', type=Path)
    args = parser.parse_args()
    if args.command == 'cache':
        print(f'key=platform-{args.stage}-{fingerprint(args.stage)}')
        print(f'path={location(args.stage).relative_to(ROOT)}')
    elif args.command == 'ensure':
        ensure(args.stage)
    elif args.command == 'bundle':
        bundle(args.destination)
    elif args.command == 'identity':
        print(json.dumps({'platform_version': release_version(), **build_identity()}, sort_keys=True))
    elif args.command == 'release-assets':
        release_assets(args.source, args.destination)
    elif args.version != release_version():
        parser.exit(1, 'Release input must match platform/VERSION on main.\n')


if __name__ == '__main__':
    main()
