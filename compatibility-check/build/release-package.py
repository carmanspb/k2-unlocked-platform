#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Build reproducible kernel-test assets; never publishes a release."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import struct
import sys
import zipfile
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / 'shared'))
from build_identity import platform_version
from device_tree import tree_description

ARTIFACTS = ROOT / 'artifacts'
FILES = ('kernel-test', 'kernel_test.py', 'WARNING.txt', 'progress_display.py')


def platform_release():
    return 'v' + platform_version(ROOT.parent)


def read_shared_kernel(directory):
    manifest = json.loads((directory / 'manifest.json').read_text())
    name = manifest.get('boot_image', '')
    release = manifest.get('module_release', '')
    if (manifest.get('schema') != 1 or manifest.get('model') != 'shared' or
            manifest.get('profile') != 'standard' or manifest.get('contains_printer_identity') is not False or
            manifest.get('models') != ['k2-plus', 'k2-pro'] or not isinstance(release, str) or
            name != release + '.img' or
            not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-k2unlocked-[0-9]+\.[0-9]+\.[0-9]+', release)):
        raise ValueError('Expected a shared, versioned K2 Plus and K2 Pro kernel build')
    with (directory / name).open('rb') as stream:
        data = stream.read(16 * 1024 * 1024 + 1)
    digest = hashlib.sha256(data).hexdigest()
    if (len(data) != 16 * 1024 * 1024 or not data.startswith(b'ANDROID!') or
            digest != manifest['files'].get(name)):
        raise ValueError('Shared boot image does not match the kernel manifest')
    return name, data, digest, release


def kernel_models(kernel, image):
    """Verify the F021 tree in both copies before allowing a base K2 trial."""
    models = ['k2-plus', 'k2-pro']
    record = json.loads((kernel / 'manifest.json').read_text())
    if 'k2' not in record.get('device_trees', []):
        return models
    size = struct.unpack_from('<I', image, 8)[0]
    end = struct.unpack_from('<I', image, 2048 + 44)[0]
    offset = 2048 + ((size + 2047) & ~2047)
    length = struct.unpack_from('<I', image, 1648)[0]
    appended = image[2048 + end:2048 + size]
    if (not 48 <= end < size or offset + length > len(image) or
            hashlib.sha256(appended).hexdigest() != record.get('dtb_sha256')):
        raise ValueError('Missing or mismatched base K2 device tree')
    def root_properties(blob):
        return {key: bytes.fromhex(value) for path, key, value in
                tree_description(blob)['properties'] if path == '/'}
    primary = root_properties(appended)
    loader = root_properties(image[offset:offset + length])
    if primary != loader or 'creality,k2-dtb' not in primary:
        raise ValueError('Bootloader and kernel must carry the same base K2 device tree')
    base = root_properties(primary['creality,k2-dtb'])
    if (base.get('compatible') != b'creality,k2\0allwinner,sun8i-t113s\0' or
            base.get('model') != b'Creality K2\0'):
        raise ValueError('Wrong embedded base K2 identity')
    return [*models, 'k2']


def add_trial_rootfs(contents, manifest, trial_rootfs, digest, kernel_release):
    trial = json.loads((trial_rootfs / 'manifest.json').read_text())
    if (trial.get('schema') != 1 or trial.get('profile') != 'shared-compatibility' or trial.get('bundle_layout') != 1 or
            trial.get('kernel_sha256') != digest or trial.get('kernel_release') != kernel_release):
        raise ValueError('Trial rootfs belongs to a different shared kernel or bundle layout')
    if 'k2' in manifest['kernel']['models']:
        sources = {'init_sha256': 'shared-trial/init', 'peripherals_sha256': 'diagnostic/peripherals.c'}
        for field, name in sources.items():
            if trial.get(field) != hashlib.sha256((ROOT / 'runtime' / name).read_bytes()).hexdigest():
                raise ValueError('Rebuild the trial filesystem for base K2 support')
    splash = trial.get('splash')
    if not isinstance(splash, dict) or set(splash) != {'renderer_sha256', 'artwork_sha256'} or not all(
            isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) for value in splash.values()):
        raise ValueError('Trial rootfs is missing the compatibility splash. Rebuild it with build-shared-trial-rootfs.py.')
    slot_writer = trial.get('slot_evidence_source_sha256')
    if not isinstance(slot_writer, str) or not re.fullmatch('[0-9a-f]{64}', slot_writer):
        raise ValueError('Trial rootfs is missing the slot evidence writer. Rebuild it with build-shared-trial-rootfs.py.')
    name = 'rootfs.squashfs'
    with (trial_rootfs / name).open('rb') as stream:
        rootfs = stream.read(32 * 1024 * 1024 + 1)
    actual = hashlib.sha256(rootfs).hexdigest()
    if (not 96 <= len(rootfs) <= 32 * 1024 * 1024 or not rootfs.startswith(b'hsqs') or
            trial['files'].get(name) != actual):
        raise ValueError('Trial rootfs differs from its manifest')
    contents[name] = rootfs
    if 'k2-pin-evidence' in trial['files']:
        helper = (trial_rootfs / 'k2-pin-evidence').read_bytes()
        if len(helper) > 1024 * 1024 or hashlib.sha256(helper).hexdigest() != trial['files']['k2-pin-evidence']:
            raise ValueError('Pin evidence helper differs from trial manifest')
        contents['k2-pin-evidence'] = helper
    manifest['files'][name] = actual
    manifest['trial_rootfs'] = name
    manifest['splash'] = splash
    manifest['trial_kind'] = 'shared-kernel-rootfs'
    for helper in ('pair_storage.py', 'pair_transaction.py', 'stock_helpers.py'):
        contents[helper] = (ROOT.parent / 'shared' / helper).read_bytes()
    for helper in ('shared_transaction.py', 'shared_workflow.py', 'root_slot_evidence.py', 'report_recommendation.py'):
        contents[helper] = (ROOT / 'runtime' / helper).read_bytes()
    contents['bundle_setup.py'] = (ROOT / 'installer/install.py').read_bytes()
    contents['boot-selection.py'] = (ROOT.parent / 'platform/update/boot-selection').read_bytes()
    contents['fw_env.config'] = b'/dev/mmcblk0p2 0x0 0x20000\n/dev/mmcblk0p3 0x0 0x20000\n'
    manifest['files'] = {name: hashlib.sha256(data).hexdigest() for name, data in contents.items()}


def write_release_package(contents, manifest, output):
    contents['release.json'] = (json.dumps(manifest, sort_keys=True, indent=2) + '\n').encode()
    output.mkdir(parents=True)
    archive = output / 'kernel-test.zip'
    with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for name, data in sorted(contents.items()):
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | (0o755 if name in ('kernel-test', 'k2-pin-evidence') else 0o644)) << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            bundle.writestr(entry, data)
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    (output / 'kernel-test.zip.sha256').write_text(checksum + '  kernel-test.zip\n')
    installer = (ROOT / 'installer/install.py').read_text()
    if manifest['release'].startswith('compat-'):
        installer = installer.replace("BUNDLED_SHA256 = None", f"BUNDLED_SHA256 = '{checksum}'")
    (output / 'kernel-test.py').write_text(installer)
    return manifest


def build(release, repository, output=None, *, kernel=None, trial_rootfs=None, trial_model=None, recovery_url=None):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,95}', release):
        raise ValueError('Use an explicit release tag without slashes')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository):
        raise ValueError('Repository must be owner/name')
    if output is None and kernel is None:
        raise ValueError('Specify --kernel for versioned artifacts or --output for an inspection bundle')
    if output is not None and (output.exists() or output.is_symlink()):
        raise ValueError('Use a fresh release output directory')
    contents = {name: (ROOT / 'runtime' / name).read_bytes() for name in FILES}
    for name in ('baseline.py', 'device_tree.py'):
        contents[name] = (ROOT.parent / 'shared' / name).read_bytes()
    manifest = {'schema': 1, 'tool': 'kernel-test', 'bundle_layout': 1, 'release': release, 'repository': repository,
                'workflow_qualified': False, 'trial_kind': 'kernel-only', 'warning_version': 3, 'recovery_wait_seconds': 600,
                'files': {name: hashlib.sha256(data).hexdigest() for name, data in contents.items()}}
    if kernel is not None:
        name, data, digest, kernel_release = read_shared_kernel(kernel)
        if output is None:
            output = ARTIFACTS / f'compatibility-check-{kernel_release}'
        contents[name] = data
        manifest['files'][name] = digest
        manifest['kernel'] = {'filename': name, 'release': kernel_release, 'sha256': digest,
                              'models': kernel_models(kernel, data)}
    if trial_rootfs is not None:
        if kernel is None:
            raise ValueError('A trial rootfs requires its matching shared kernel')
        add_trial_rootfs(contents, manifest, trial_rootfs, digest, kernel_release)
    if trial_model is not None:
        if recovery_url is None:
            recovery_url = (f'https://github.com/{repository}/blob/main/'
                            'docs/user-guide/kernel-compatibility.md#recovery')
        url = urlparse(recovery_url or '')
        if trial_rootfs is None or url.scheme != 'https' or not url.netloc:
            raise ValueError('Boot trials require a matching rootfs and an HTTPS recovery guide')
        models = manifest['kernel']['models']
        trial_models = models if trial_model == 'all' else [trial_model]
        if any(model not in models for model in trial_models):
            raise ValueError('No supported stock boot profile for this model')
        contents['stock-boot-template'] = (ROOT / 'runtime' / 'stock-boot-template').read_bytes()
        manifest['files']['stock-boot-template'] = hashlib.sha256(contents['stock-boot-template']).hexdigest()
        manifest.update(workflow_qualified=True, trial_models=trial_models, recovery_url=recovery_url)
    return write_release_package(contents, manifest, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release', help='Exact release tag (default: the resolved Platform release tag)')
    parser.add_argument('--repository', default='carmanspb/k2-unlocked-platform')
    parser.add_argument('--kernel', type=Path, required=True, help='Include the immutable shared kernel artifacts directory')
    parser.add_argument('--trial-rootfs', type=Path, required=True, help='Include the matching read-only trial rootfs')
    parser.add_argument('--trial-model', default='all', choices=('all', 'k2-plus', 'k2-pro', 'k2'),
                        help='Limit the stock boot profile to one model (default: all embedded models)')
    parser.add_argument('--recovery-url', help='Override the default HTTPS recovery guide')
    parser.add_argument('--output', type=Path,
                        help='Override the default artifacts/compatibility-check-<kernel-release> directory')
    args = parser.parse_args()
    try:
        build(args.release if args.release is not None else platform_release(),
              args.repository, args.output, kernel=args.kernel, trial_rootfs=args.trial_rootfs,
              trial_model=args.trial_model, recovery_url=args.recovery_url)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, str(error) + '\n')
    print('Prepared installer, ZIP and checksum.')


if __name__ == '__main__':
    main()
