#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Build, verify and collect reusable Platform layers locally or in CI."""
import argparse
import hashlib
import json
import os
import platform as host_platform
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import tarfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'platform/build/support'))
import base_archives
from build_identity import checked_version, component_version
from rootfs_layers import artifact_root, digest, read_rootfs, release_version, write_json
from resolve_services import resolve
import released_layers

WORK = ROOT / 'work/ci'
KERNEL = ROOT / 'kernel/artifacts'
CANDIDATE = WORK / 'candidate'
SERVICES_PACKAGE = WORK / 'platform-services/k2-platform-services-linux-armv7.tar.gz'
LINUX_LAYOUT = 'platform/build/support/linux_layout.py'
PROFILES = {'alpine': 'k2-alpine', 'linux-base': 'k2-linux-base', 'platform': 'k2-base-system'}
STAGES = ('kernel', *PROFILES, 'diagnostic-userspace', 'compatibility-rootfs', 'compatibility-bundle')
COMPATIBILITY_ASSETS = ('kernel-test.py', 'kernel-test.zip', 'kernel-test.zip.sha256')
PARENTS = {'linux-base': ('alpine',), 'platform': ('linux-base',),
           'compatibility-rootfs': ('kernel', 'diagnostic-userspace'),
           'compatibility-bundle': ('kernel', 'compatibility-rootfs')}
TREE = 'platform/build/support/rootfs_tree.py'
CONTENT_POLICY = 'platform/build/support/runtime_contents.py'
DERIVE = 'platform/build/support/derive_rootfs.py'
LAYERS = 'platform/build/support/rootfs_layers.py'
IDENTITY = 'shared/build_identity.py'
PAIR = ('shared/pair_storage.py', 'shared/pair_transaction.py')
SOURCES = {
    'kernel': ('kernel/build', 'kernel/boot', 'kernel/configs', 'kernel/drivers',
               'kernel/dts', 'kernel/external', 'kernel/patches', 'kernel/validate', 'kernel/tests/audit-shared-boot.py',
               'compatibility-check/support/prepare-diagnostic.py', 'shared/device_tree.py', 'shared/boot_image.py',
               'shared/build_cache.py', IDENTITY, 'platform/build/build-kernel.sh'),
    'alpine': ('platform/rootfs/profiles/system/alpine.lock.json',
               'platform/rootfs/profiles/system/media-runtime.lock.json',
               'platform/rootfs/profiles/system/media-licenses',
               'platform/build/support/media_runtime.py',
               'platform/rootfs/profiles/system/python-inputs.lock.json',
               'platform/rootfs/profiles/system/python-build-apks.lock.json',
               'platform/build/build-alpine.py', 'platform/build/build-component-wheels.py',
               'platform/build/support/runtime_python.py', TREE, CONTENT_POLICY, LAYERS, IDENTITY,
               'shared/build_cache.py', 'platform/build/build-alpine.sh'),
    'linux-base': ('platform/build/build-linux-base.py', DERIVE, TREE, CONTENT_POLICY, LINUX_LAYOUT, LAYERS),
    'platform': ('platform/build/build-platform.py', 'platform/build/support/platform_services.py',
                 'platform/build/support/installer_bundle.py', 'platform/slot-trial',
                 'compatibility-check/runtime/stock-boot-template', 'shared/baseline.py', 'shared/stock_helpers.py',
                 'platform/update',
                 'platform/rootfs/profiles/system/native',
                 'platform/rootfs/profiles/system/openrc',
                 'platform/rootfs/profiles/system/assets',
                 'platform/build/build-platform.sh', DERIVE, TREE, CONTENT_POLICY, LINUX_LAYOUT, LAYERS, *PAIR),
    'diagnostic-userspace': ('platform/build/build-diagnostics.sh', 'compatibility-check/build/build-diagnostic-userspace.py',
                             'compatibility-check/runtime/diagnostic', 'compatibility-check/support', 'shared'),
    'compatibility-rootfs': ('compatibility-check/build/build-shared-trial-rootfs.py',
                             'compatibility-check/build/wifi-modules.py',
                             'compatibility-check/build/release-package.py',
                             'compatibility-check/support', 'compatibility-check/runtime', 'compatibility-check/assets',
                             'shared'),
    'compatibility-bundle': ('compatibility-check/build/release-package.py', 'compatibility-check/runtime',
                             'compatibility-check/installer', 'compatibility-check/support', 'shared',
                             'platform/update/boot-selection',
                             ':(exclude)compatibility-check/installer/confirmed-hardware.json'),
}


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True).strip()


def read_json(path):
    return json.loads(path.read_text())


def kernel_directory():
    manifests = list(KERNEL.glob('*/manifest.json'))
    if len(manifests) != 1:
        raise ValueError('Expected exactly one shared kernel artifact directory')
    return manifests[0].parent


def location(stage):
    if stage == 'kernel':
        return KERNEL
    if stage in PROFILES:
        return artifact_root() / stage
    return ROOT / 'compatibility-check/artifacts' / stage


def receipt(stage):
    return location(stage) / 'ci-provenance.json'


RECIPES = dict.fromkeys(STAGES, 2)


def host_identity():
    release = host_platform.freedesktop_os_release()
    return {'distribution': release['ID'], 'version': release['VERSION_ID'],
            'architecture': host_platform.machine()}


def parent_inputs(parent):
    record = read_json(receipt(parent))
    if parent in base_archives.STAGES:
        return base_archives.manifest_inputs(location(parent), record)
    return record['files']


def fingerprint(stage):
    # Bump a stage's recipe revision if its coordinator invocation changes.
    files = [name for name in git('ls-files', '--cached', '--others', '--exclude-standard', '--', 'platform/build/host-tools.sh',
                               *SOURCES[stage]).splitlines() if not name.endswith('.md')]
    record = {'stage': stage, 'recipe': RECIPES[stage], 'runner': host_identity(),
              'sources': {name: digest(ROOT / name) for name in files},
              'parents': {parent: parent_inputs(parent) for parent in PARENTS.get(stage, ())}}
    if stage == 'platform':
        record['platform_version'] = release_version()
    elif stage == 'kernel':
        record['kernel_version'] = component_version(ROOT, 'kernel')
    elif stage == 'compatibility-bundle':
        record['compatibility_version'] = component_version(ROOT, 'compatibility')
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
    if stage == 'diagnostic-userspace':
        manifest = read_json(folder / 'manifest.json')
        if manifest.get('contains_printer_identity') is not False:
            raise ValueError('Diagnostic userspace contains private inputs')
        files = [folder / name for name in manifest['files']]
        if any(digest(path) != manifest['files'][path.name] for path in files):
            raise ValueError('Diagnostic userspace checksum differs')
        return [*files, folder / 'manifest.json']
    if stage == 'compatibility-rootfs':
        manifest = read_json(folder / 'manifest.json')
        if digest(folder / 'rootfs.squashfs') != manifest['files']['rootfs.squashfs']:
            raise ValueError('Compatibility rootfs checksum differs')
        return [folder / 'manifest.json', folder / 'rootfs.squashfs']
    if stage == 'compatibility-bundle':
        return [folder / name for name in COMPATIBILITY_ASSETS]
    kernel = kernel_directory()
    manifest_path = kernel / 'manifest.json'
    manifest = read_json(manifest_path)
    names = {kernel.name + '.img', 'modules.tar', 'kernel.config'}
    if (manifest['model'] != 'shared' or manifest['profile'] != 'standard' or
            manifest['kernel_version'] != component_version(ROOT, 'kernel') or
            manifest['boot_image'] != kernel.name + '.img' or manifest['module_release'] != kernel.name or
            manifest['contains_printer_identity'] is not False or set(manifest['files']) != names):
        raise ValueError('Unexpected shared kernel manifest')
    files = [kernel / name for name in sorted(names)]
    if any(digest(file) != manifest['files'][file.name] for file in files):
        raise ValueError('Kernel artifact checksum differs')
    return [*files, manifest_path]


def build(stage):
    scripts = ROOT / 'platform/build'
    if stage == 'linux-base':
        command = [sys.executable, 'platform/build/build-linux-base.py']
    elif stage.startswith('compatibility-') or stage == 'diagnostic-userspace':
        build_compatibility(stage)
        return
    else:
        command = ['bash', scripts / f'build-{stage}.sh']
    subprocess.run(command, cwd=ROOT, check=True)


def build_compatibility(stage):
    scripts = ROOT / 'compatibility-check/build'
    target = location(stage)
    if stage == 'diagnostic-userspace':
        subprocess.run(['bash', 'platform/build/build-diagnostics.sh', target], cwd=ROOT, check=True)
        return
    if stage == 'compatibility-rootfs':
        command = [sys.executable, scripts / 'build-shared-trial-rootfs.py', '--kernel', kernel_directory(),
                   '--userspace', location('diagnostic-userspace'), '--output', target]
    else:
        command = [sys.executable, scripts / 'release-package.py', '--kernel', kernel_directory(),
                   '--trial-rootfs', location('compatibility-rootfs'), '--output', target,
                   '--release', 'compat-' + fingerprint(stage)]
    subprocess.run(command, cwd=ROOT, check=True)


def reuse_candidate(stage, key):
    index = CANDIDATE / 'build-index.json'
    if not index.is_file():
        return False
    candidate = read_json(index)
    record = candidate['artifacts'].get(stage)
    if record is None or record['input_sha256'] != key:
        return False
    if stage in base_archives.STAGES:
        previous = checked_version(candidate['platform_version'])
        source = CANDIDATE / 'platform/artifacts' / previous / stage
        if not source.resolve().is_relative_to(CANDIDATE.resolve()):
            raise ValueError('Unexpected base archive candidate path')
        return base_archives.restore(source, location(stage), stage, PROFILES[stage], record, key, release_version())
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


def cache_location(stage, key):
    return WORK / 'base-archives' / stage / key if stage in base_archives.STAGES else location(stage)


def reuse_base_cache(stage, key):
    if stage not in base_archives.STAGES:
        return False
    source = cache_location(stage, key)
    if not source.is_dir():
        return False
    metadata = read_json(source / 'ci-provenance.json')
    if metadata.get('input_sha256') != key:
        raise ValueError(f'{stage} shared cache input fingerprint differs')
    return base_archives.restore(source, location(stage), stage, PROFILES[stage], metadata, key, release_version())


def ensure(stage, force=False):
    key = fingerprint(stage)
    record = receipt(stage)
    if force and location(stage).exists():
        raise ValueError(f'Move existing {stage} outputs aside before forcing a rebuild')
    cached = not force and (record.exists() or reuse_base_cache(stage, key) or reuse_candidate(stage, key))
    if not cached:
        build(stage)
    checksums = {path.relative_to(ROOT).as_posix(): digest(path) for path in outputs(stage)}
    if cached:
        metadata = read_json(record)
        if metadata.get('input_sha256') != key or metadata.get('files') != checksums:
            raise ValueError(f'{stage} cache failed provenance verification')
    else:
        write_json(record, {'input_sha256': key, 'files': checksums, 'source_revision': git('rev-parse', 'HEAD')})
    if stage in base_archives.STAGES:
        base_archives.remember(location(stage), cache_location(stage, key))
    print(f'{stage}: {"verified cached artifact" if cached else "built and verified"}')


def build_identity():
    if not (ROOT / '.git').exists():
        return {'source_revision': None, 'build_label': 'exported'}
    return {'source_revision': git('rev-parse', 'HEAD'),
            'build_label': git('describe', '--match', 'v[0-9]*', '--tags', '--always', '--dirty')}


PARALLEL_LAYERS = {
    'kernel': ('kernel',),
    'runtime': ('alpine', 'linux-base', 'platform'),
    'diagnostic': ('diagnostic-userspace',),
}


def verify_layer(stage):
    metadata = read_json(receipt(stage))
    paths = outputs(stage)
    checksums = {path.relative_to(ROOT).as_posix(): digest(path) for path in paths}
    if metadata.get('input_sha256') != fingerprint(stage) or metadata.get('files') != checksums:
        raise ValueError(f'{stage} artifact failed provenance verification')
    return [receipt(stage), *paths]


def archive_layers(destination, stages):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(destination, 'w', dereference=True) as archive:
        for stage in stages:
            for path in verify_layer(stage):
                archive.add(path, arcname=path.relative_to(ROOT).as_posix(), recursive=False)


def restore_layers(directory):
    for group, stages in PARALLEL_LAYERS.items():
        with tarfile.open(directory / f'platform-layer-inputs-{group}/layers.tar') as archive:
            roots = [location(stage).relative_to(ROOT) for stage in stages]
            members = archive.getmembers()
            for member in members:
                path = Path(member.name)
                if not member.isfile() or '..' in path.parts or not any(path.is_relative_to(root) for root in roots):
                    raise ValueError(f'Unexpected {group} layer archive member: {member.name}')
            archive.extractall(ROOT, filter='data')
        expected = [path.relative_to(ROOT).as_posix() for stage in stages for path in verify_layer(stage)]
        if sorted(member.name for member in members) != sorted(expected):
            raise ValueError(f'Unexpected file inventory in {group} layer archive')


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
               {'schema': 3, **build_identity(), 'platform_version': release_version(), 'artifacts': records})


def archive_distribution_tools(destination, revision):
    subprocess.run([
        'git', 'archive', '--format=tar', '--output', str(destination.absolute()), revision,
        'platform/build/build-slot-rootfs.py', 'platform/build/support',
        'platform/slot-trial', 'platform/update', 'compatibility-check/support/prepare-diagnostic.py',
        'compatibility-check/runtime/stock-boot-template', 'shared',
    ], cwd=ROOT, check=True)


def archive_distribution_kernel(source, destination, records):
    paths = [Path(name) for name in records]
    if len({path.parent for path in paths}) != 1:
        raise ValueError('Expected one shared kernel artifact directory')
    names = {path.name for path in paths}
    manifest_path = next((path for path in paths if path.name == 'manifest.json'), None)
    if manifest_path is None:
        raise ValueError('Shared kernel manifest missing from build index')
    manifest = read_json(source / manifest_path)
    if (manifest.get('model') != 'shared'
            or manifest.get('boot_image') not in names
            or names != {manifest['boot_image'], 'modules.tar', 'kernel.config', 'manifest.json'}
            or set(manifest['files']) != names - {'manifest.json'}
            or any(digest(source / manifest_path.parent / name) != sha
                   for name, sha in manifest['files'].items())):
        raise ValueError('Shared kernel release artifacts do not match their manifest')
    with tarfile.open(destination, 'w') as archive:
        for path in sorted(paths):
            archive.add(source / path, arcname=path.name, recursive=False)


def verify_platform_version(archive, version):
    with tarfile.open(archive) as rootfs:
        member = rootfs.getmember('usr/lib/os-release')
        if not member.isfile():
            raise ValueError('Platform os-release is not a regular file')
        with rootfs.extractfile(member) as stream:
            versions = [line for line in stream.read().decode().splitlines()
                        if line.startswith('K2_PLATFORM_VERSION=')]
    if versions != [f'K2_PLATFORM_VERSION="{version}"']:
        raise ValueError('Platform rootfs version does not match release')


def release_assets(source, destination):
    index = read_json(source / 'build-index.json')
    version = release_version()
    if index['source_revision'] != git('rev-parse', 'HEAD') or index['platform_version'] != version:
        raise ValueError('Artifact run and release checkout do not match')
    if index.get('schema') != 3:
        raise ValueError('Unexpected Platform build index schema')
    manifest_name = f'platform/artifacts/{version}/platform/manifest.json'
    manifest = read_json(source / manifest_name)
    if manifest.get('platform_version') != version:
        raise ValueError('Release Platform manifest version differs')
    for stage in STAGES:
        for name, sha256 in index['artifacts'][stage]['files'].items():
            path = source / name
            if not path.resolve().is_relative_to(source.resolve()) or digest(path) != sha256:
                raise ValueError(f'{stage} release artifact checksum differs')
    platform_archive = f'platform/artifacts/{version}/platform/rootfs.tar'
    bundle = 'compatibility-check/artifacts/compatibility-bundle'
    for stage, names in (('platform', (platform_archive, manifest_name)),
                         ('compatibility-bundle', tuple(f'{bundle}/{name}' for name in COMPATIBILITY_ASSETS))):
        if not set(names) <= index['artifacts'][stage]['files'].keys():
            raise ValueError(f'{stage} release files missing from the build index')
    verify_platform_version(source / platform_archive, version)
    verify_compatibility_bundle(source / bundle)
    destination.mkdir()
    shutil.copyfile(source / platform_archive, destination / 'rootfs.tar')
    for name in COMPATIBILITY_ASSETS:
        shutil.copyfile(source / bundle / name, destination / name)
    archive_distribution_kernel(source, destination / 'kernel-bundle.tar',
                                index['artifacts']['kernel']['files'])
    archive_distribution_tools(destination / 'platform-tools.tar', index['source_revision'])
    released = released_layers.export_layers(source, destination, index['artifacts'])
    write_json(destination / 'distribution-assets.json', {
        **released,
        'schema': 1, 'platform_version': version, 'source_revision': index['source_revision'],
        'kernel_version': component_version(ROOT, 'kernel'),
        'compatibility_version': component_version(ROOT, 'compatibility'),
        'release_required': os.environ.get('K2_PLATFORM_RELEASE_REQUIRED', 'true') == 'true',
        'compatibility_check': index['artifacts']['compatibility-bundle'],
        'files': {name: digest(destination / name) for name in
                  ('rootfs.tar', 'kernel-bundle.tar', 'platform-tools.tar')},
    })


def verify_compatibility_bundle(bundle, release=None):
    checksum = (bundle / 'kernel-test.zip.sha256').read_text().split()[0]
    if checksum != digest(bundle / 'kernel-test.zip'):
        raise ValueError('Compatibility bundle checksum differs')
    with tempfile.TemporaryDirectory(prefix='platform-check-') as directory:
        target = Path(directory) / 'bundle'
        installer = [sys.executable, bundle / 'kernel-test.py', '--directory', target]
        # CI has no printer identity. Exercise the shipped launcher's offline
        # installer directly, keeping stock eligibility checks on the printer CLI.
        launcher = runpy.run_path(str(bundle / 'kernel-test.py'))
        launcher['install'](release or f'v{release_version()}', launcher['DEFAULT_REPOSITORY'],
                            target, bundle / 'kernel-test.zip', checksum)
        manifest = read_json(target / 'release.json')
        if (manifest.get('workflow_qualified') is not True or
                manifest.get('trial_kind') != 'shared-kernel-rootfs' or manifest.get('bundle_layout') != 1):
            raise ValueError('Compatibility release requires a complete boot-check bundle')
        subprocess.run([*installer, '--info'], cwd=ROOT, check=True)


def verify_extended():
    verify_compatibility_bundle(location('compatibility-bundle'))
    with tempfile.TemporaryDirectory(prefix='platform-check-') as directory:
        busybox = Path(directory) / 'busybox'
        shutil.copyfile(location('diagnostic-userspace') / 'busybox', busybox)
        busybox.chmod(0o700)
        subprocess.run(['qemu-arm', busybox, 'ash', '-ec',
                        '[ "$((0x2 & 2))" -eq 2 ] && [ "$((0x600000 & 0x600000))" -eq 6291456 ]'],
                       cwd=ROOT, check=True)

def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('cache', 'ensure', 'restore-release'):
        command = commands.add_parser(name)
        command.add_argument('stage', choices=STAGES)
        if name == 'ensure':
            command.add_argument('--force', action='store_true')
    commands.add_parser('bundle').add_argument('destination', type=Path)
    archive = commands.add_parser('archive-layers')
    archive.add_argument('destination', type=Path)
    archive.add_argument('group', choices=PARALLEL_LAYERS)
    commands.add_parser('restore-layers').add_argument('directory', type=Path)
    commands.add_parser('all')
    commands.add_parser('verify-extended')
    commands.add_parser('identity')
    commands.add_parser('resolve-services').add_argument('channel', choices=('development', 'release'))
    commands.add_parser('validate-release').add_argument('version')
    assets = commands.add_parser('release-assets')
    assets.add_argument('source', type=Path)
    assets.add_argument('destination', type=Path)
    return parser.parse_args(), parser


def main():
    args, parser = parse_args()
    if args.command == 'cache':
        key = fingerprint(args.stage)
        print(f'key=platform-{args.stage}-{key}')
        print(f'path={cache_location(args.stage, key).relative_to(ROOT)}')
    elif args.command == 'ensure':
        ensure(args.stage, args.force)
    elif args.command == 'verify-extended':
        verify_extended()
    elif args.command == 'restore-release':
        stage = args.stage
        if stage in released_layers.LAYERS and not receipt(stage).exists():
            key = fingerprint(stage)
            if not reuse_candidate(stage, key):
                released_layers.recover(ROOT, stage, key)
    elif args.command == 'all':
        for stage in STAGES:
            ensure(stage)
    elif args.command == 'archive-layers':
        archive_layers(args.destination, PARALLEL_LAYERS[args.group])
    elif args.command == 'restore-layers':
        restore_layers(args.directory)
    elif args.command == 'bundle':
        bundle(args.destination)
    elif args.command == 'resolve-services':
        resolve(args.channel, SERVICES_PACKAGE.parent)
    elif args.command == 'identity':
        print(json.dumps({'platform_version': release_version(), **build_identity()}, sort_keys=True))
    elif args.command == 'release-assets':
        release_assets(args.source, args.destination)
    elif args.version != release_version():
        parser.exit(1, 'Release input must match the effective Platform build version.\n')


if __name__ == '__main__':
    main()
