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
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'platform/build/support'))
from rootfs_layers import artifact_root, digest, read_rootfs, release_version
from service_package import LOCK, service_digest
from resolve_services import resolve

WORK = ROOT / 'work/ci'
KERNEL = ROOT / 'kernel/artifacts'
CANDIDATE = WORK / 'candidate'
SERVICES_PACKAGE = WORK / 'platform-services/k2-platform-services-linux-armv7.tar.gz'
LINUX_LAYOUT = 'platform/build/support/linux_layout.py'
PROFILES = {'alpine': 'k2-alpine', 'linux-base': 'k2-linux-base', 'platform': 'k2-base-system'}
STAGES = ('kernel', *PROFILES, 'developer-boot', 'diagnostic-userspace', 'compatibility-rootfs', 'compatibility-bundle')
COMPATIBILITY_ASSETS = ('kernel-test.py', 'kernel-test.zip', 'kernel-test.zip.sha256')
PARENTS = {'linux-base': ('alpine',), 'platform': ('linux-base',), 'developer-boot': ('platform', 'kernel'),
           'compatibility-rootfs': ('kernel', 'diagnostic-userspace'),
           'compatibility-bundle': ('kernel', 'compatibility-rootfs')}
TREE = 'platform/build/support/rootfs_tree.py'
DERIVE = 'platform/build/support/derive_rootfs.py'
LAYERS = 'platform/build/support/rootfs_layers.py'
IDENTITY = 'shared/build_identity.py'
PAIR = ('shared/pair_storage.py', 'shared/pair_transaction.py')
SOURCES = {
    'kernel': ('kernel/VERSION', 'kernel/build', 'kernel/boot', 'kernel/configs', 'kernel/drivers',
               'kernel/dts', 'kernel/patches', 'kernel/validate', 'kernel/tests/audit-shared-boot.py',
               'compatibility-check/support/prepare-diagnostic.py', 'shared/baseline.py', 'shared/boot_image.py',
               'shared/build_cache.py', IDENTITY, 'platform/build/build-kernel.sh'),
    'alpine': ('platform/VERSION', 'platform/rootfs/profiles/system/alpine.lock.json',
               'platform/rootfs/profiles/system/python-inputs.lock.json',
               'platform/rootfs/profiles/system/python-build-apks.lock.json',
               'platform/build/build-alpine.py', 'platform/build/build-component-wheels.py',
               'platform/build/support/runtime_python.py', TREE, LAYERS, IDENTITY,
               'shared/build_cache.py', 'platform/build/build-alpine.sh'),
    'linux-base': ('platform/build/build-linux-base.py', DERIVE, TREE, LINUX_LAYOUT, LAYERS),
    'platform': ('platform/build/build-platform.py', 'platform/build/support/platform_services.py',
                 'platform/build/support/installer_bundle.py', 'platform/slot-trial',
                 'compatibility-check/runtime/stock-boot-template', 'shared/baseline.py', 'shared/stock_helpers.py',
                 'platform/update',
                 'platform/rootfs/profiles/system/native',
                 'platform/build/support/service_package.py', LOCK.relative_to(ROOT).as_posix(),
                 'platform/build/build-platform.sh', DERIVE, TREE, LINUX_LAYOUT, LAYERS, *PAIR),
    'developer-boot': ('platform/build/build-developer-boot.py', 'platform/build/support/installer_bundle.py', 'platform/build/build-platform.sh', 'platform/slot-trial',
                       'platform/build/support/slot_rootfs.py', 'platform/build/support/slot-overlay-init.c',
                       'platform/build/support/platform_services.py', 'platform/build/support/service_package.py',
                       'platform/update/boot-selection', 'compatibility-check/build/release-package.py',
                       'compatibility-check/runtime/stock-boot-template', 'shared/baseline.py',
                       'shared/stock_helpers.py', LAYERS, *PAIR),
    'diagnostic-userspace': ('platform/build/build-diagnostics.sh', 'compatibility-check/build/build-diagnostic-userspace.py',
                             'compatibility-check/runtime/diagnostic', 'compatibility-check/support', 'shared'),
    'compatibility-rootfs': ('compatibility-check/build/build-shared-trial-rootfs.py',
                             'compatibility-check/build/release-package.py',
                             'compatibility-check/support', 'compatibility-check/runtime', 'compatibility-check/assets',
                             'shared'),
    'compatibility-bundle': ('compatibility-check/build/release-package.py', 'compatibility-check/runtime',
                             'compatibility-check/installer', 'compatibility-check/support', 'shared', 'platform/VERSION',
                             'platform/update/boot-selection'),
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
    if stage == 'kernel':
        return KERNEL
    return artifact_root() / stage


def receipt(stage):
    return location(stage) / 'ci-provenance.json'


RECIPES = dict.fromkeys(STAGES, 2)


def host_identity():
    release = host_platform.freedesktop_os_release()
    return {'distribution': release['ID'], 'version': release['VERSION_ID'],
            'architecture': host_platform.machine()}


def fingerprint(stage):
    # Bump a stage's recipe revision if its coordinator invocation changes.
    files = [name for name in git('ls-files', '--cached', '--others', '--exclude-standard', '--', 'platform/build/host-tools.sh',
                               *SOURCES[stage]).splitlines() if not name.endswith('.md')]
    record = {'stage': stage, 'recipe': RECIPES[stage], 'runner': host_identity(),
              'sources': {name: digest(ROOT / name) for name in files},
              'parents': {parent: read_json(receipt(parent))['files'] for parent in PARENTS.get(stage, ())}}
    if stage != 'kernel':
        record['platform_version'] = release_version()
    if stage == 'platform':
        record['services_sha256'] = service_digest(SERVICES_PACKAGE)
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


def outputs(stage):
    folder = location(stage)
    if stage in PROFILES:
        _, manifest = read_rootfs(folder, PROFILES[stage], release_version())
        if stage == 'platform' and manifest.get('platform_services_sha256') != service_digest(SERVICES_PACKAGE):
            raise ValueError('Platform Services package differs from the selected dependency')
        parents = PARENTS.get(stage, ())
        if parents:
            parent = location(parents[0]) / 'rootfs.tar'
            expected = read_json(receipt(parents[0]))['files'][parent.relative_to(ROOT).as_posix()]
            if manifest.get('parent_rootfs_sha256') != expected:
                raise ValueError(f'{stage} parent rootfs differs')
        return [folder / 'rootfs.tar', folder / 'manifest.json']
    if stage == 'developer-boot':
        return [folder / f'k2-linux-base-trial{variant}-{release_version()}.zip'
                for variant in ('', '-squashfs')]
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
            manifest['kernel_version'] != (ROOT / 'kernel/VERSION').read_text().strip() or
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
    elif stage == 'developer-boot':
        subprocess.run(['bash', '-c', 'source platform/build/host-tools.sh; ensure_packages e2fsprogs libarchive13t64'],
                       cwd=ROOT, check=True)
        command = [sys.executable, 'platform/build/build-developer-boot.py', '--kernel', kernel_directory(),
                   '--services-package', SERVICES_PACKAGE]
    elif stage.startswith('compatibility-') or stage == 'diagnostic-userspace':
        build_compatibility(stage)
        return
    elif stage == 'platform':
        command = ['bash', scripts / 'build-platform.sh', SERVICES_PACKAGE]
    else:
        command = ['bash', scripts / f'build-{stage}.sh']
    if stage in ('platform', 'developer-boot'):
        service_digest(SERVICES_PACKAGE)
    subprocess.run(command, cwd=ROOT, check=True)
    if stage == 'developer-boot':
        build_squashfs(command)


def build_squashfs(command):
    subprocess.run(['bash', 'platform/build/build-platform.sh', '--toolchain-only'], cwd=ROOT, check=True)
    compiler = WORK / 'armv7-eabihf--musl--stable-2024.05-1/bin/arm-buildroot-linux-musleabihf-gcc'
    subprocess.run([*command, '--squashfs', '--cc', compiler], cwd=ROOT, check=True)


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
                   '--release', f'v{release_version()}']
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


def ensure(stage, force=False):
    key = fingerprint(stage)
    record = receipt(stage)
    if force and location(stage).exists():
        raise ValueError(f'Move existing {stage} outputs aside before forcing a rebuild')
    cached = not force and (record.exists() or reuse_candidate(stage, key))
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
    services = read_json(Path(os.environ.get('K2_PLATFORM_SERVICES_METADATA', LOCK)))
    if services['sha256'] != service_digest(SERVICES_PACKAGE):
        raise ValueError('Platform Services provenance differs')
    write_json(destination / 'build-index.json',
               {'schema': 2, 'platform_services': services, **build_identity(), 'platform_version': release_version(), 'artifacts': records})


def validate_release_dependency(index, version):
    dependency = index.get('platform_services', {})
    if (index.get('schema') != 2 or dependency.get('channel') != 'release' or
            not dependency.get('published_at') or type(dependency.get('prerelease')) is not bool):
        raise ValueError('Release requires a published Platform Services dependency')
    if dependency['prerelease'] and '-' not in version:
        raise ValueError('Stable Platform releases require stable Platform Services')
    if dependency.get('asset_digest') != 'sha256:' + dependency.get('sha256', ''):
        raise ValueError('Platform Services release asset checksum differs from package provenance')


def release_assets(source, destination):
    index = read_json(source / 'build-index.json')
    version = release_version()
    if index['source_revision'] != git('rev-parse', 'HEAD') or index['platform_version'] != version:
        raise ValueError('Artifact run and release checkout do not match')
    validate_release_dependency(index, version)
    manifest_name = f'platform/artifacts/{version}/platform/manifest.json'
    manifest = read_json(source / manifest_name)
    if manifest.get('platform_version') != version:
        raise ValueError('Release Platform manifest version differs')
    if manifest['platform_services_sha256'] != index['platform_services']['sha256']:
        raise ValueError('Release Platform Services provenance differs')
    for stage in STAGES:
        for name, sha256 in index['artifacts'][stage]['files'].items():
            path = source / name
            if not path.resolve().is_relative_to(source.resolve()) or digest(path) != sha256:
                raise ValueError(f'{stage} release artifact checksum differs')
    platform_archive = f'platform/artifacts/{version}/platform/rootfs.tar'
    bundle = f'platform/artifacts/{version}/compatibility-bundle'
    for stage, names in (('platform', (platform_archive, manifest_name)),
                         ('compatibility-bundle', tuple(f'{bundle}/{name}' for name in COMPATIBILITY_ASSETS))):
        if not set(names) <= index['artifacts'][stage]['files'].keys():
            raise ValueError(f'{stage} release files missing from the build index')
    verify_compatibility_bundle(source / bundle)
    destination.mkdir()
    shutil.copyfile(source / platform_archive, destination / 'rootfs.tar')
    for name in COMPATIBILITY_ASSETS:
        shutil.copyfile(source / bundle / name, destination / name)


def verify_developer_boot(path, squashfs):
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        if (manifest.get('layout') == 'squashfs-overlay') != squashfs:
            raise ValueError('Unexpected Developer Boot filesystem layout')
        for name in ('boot.img', 'rootfs.ext4'):
            with archive.open(name) as stream:
                actual = hashlib.file_digest(stream, 'sha256').hexdigest()
            if actual != manifest['files'][name]:
                raise ValueError(f'Developer Boot {name} checksum differs')


def verify_compatibility_bundle(bundle):
    checksum = (bundle / 'kernel-test.zip.sha256').read_text().split()[0]
    if checksum != digest(bundle / 'kernel-test.zip'):
        raise ValueError('Compatibility bundle checksum differs')
    with tempfile.TemporaryDirectory(prefix='platform-check-') as directory:
        target = Path(directory) / 'bundle'
        installer = [sys.executable, bundle / 'kernel-test.py', '--directory', target]
        subprocess.run([*installer, '--archive', bundle / 'kernel-test.zip', '--sha256', checksum,
                        '--release', f'v{release_version()}'], cwd=ROOT, check=True)
        manifest = read_json(target / 'release.json')
        if (manifest.get('workflow_qualified') is not True or
                manifest.get('trial_kind') != 'shared-kernel-rootfs' or manifest.get('bundle_layout') != 1):
            raise ValueError('Compatibility release requires a complete boot-check bundle')
        subprocess.run([*installer, '--info'], cwd=ROOT, check=True)


def verify_extended():
    for path in outputs('developer-boot'):
        verify_developer_boot(path, '-squashfs-' in path.name)
    verify_compatibility_bundle(location('compatibility-bundle'))
    with tempfile.TemporaryDirectory(prefix='platform-check-') as directory:
        busybox = Path(directory) / 'busybox'
        shutil.copyfile(location('diagnostic-userspace') / 'busybox', busybox)
        busybox.chmod(0o700)
        subprocess.run(['qemu-arm', busybox, 'ash', '-ec',
                        '[ "$((0x2 & 2))" -eq 2 ] && [ "$((0x600000 & 0x600000))" -eq 6291456 ]'],
                       cwd=ROOT, check=True)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('cache', 'ensure'):
        command = commands.add_parser(name)
        command.add_argument('stage', choices=STAGES)
        if name == 'ensure':
            command.add_argument('--force', action='store_true')
    commands.add_parser('bundle').add_argument('destination', type=Path)
    commands.add_parser('all')
    commands.add_parser('verify-extended')
    commands.add_parser('identity')
    commands.add_parser('resolve-services').add_argument('channel', choices=('development', 'release'))
    commands.add_parser('validate-release').add_argument('version')
    assets = commands.add_parser('release-assets')
    assets.add_argument('source', type=Path)
    assets.add_argument('destination', type=Path)
    args = parser.parse_args()
    if args.command == 'cache':
        print(f'key=platform-{args.stage}-{fingerprint(args.stage)}')
        print(f'path={location(args.stage).relative_to(ROOT)}')
    elif args.command == 'ensure':
        ensure(args.stage, args.force)
    elif args.command == 'verify-extended':
        verify_extended()
    elif args.command == 'all':
        for stage in STAGES:
            ensure(stage)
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
