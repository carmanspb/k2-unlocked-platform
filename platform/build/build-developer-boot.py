#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Package shared K2 startup services for one developer boot."""
import argparse
import io
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tarfile
import tempfile
import sys
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE / 'support'))
from rootfs_layers import artifact_root, digest, read_rootfs, release_version
from platform_services import firmware_only_paths
from slot_rootfs import build_slot_rootfs
DEVELOPER = ROOT / 'platform/slot-trial'
BOOT_TOOL = ROOT / 'platform/services/platform/boot-selection'
TEMPLATE = ROOT / 'compatibility-check/runtime/stock-boot-template'


def build_rootfs(base, modules, output):
    with tarfile.open(output, 'w') as target:
        with tarfile.open(base) as archive:
            names = set()
            excluded = firmware_only_paths()
            for item in archive:
                if item.name in excluded:
                    continue
                names.add(item.name)
                target.addfile(item, archive.extractfile(item) if item.isfile() else None)
        with tarfile.open(modules) as archive:
            for item in archive:
                if not item.name.startswith('lib/modules/'):
                    raise ValueError('Unexpected kernel module archive path')
                for parent in reversed(Path(item.name).parents):
                    if str(parent) not in names and parent != Path('.'):
                        directory = tarfile.TarInfo(str(parent))
                        directory.type = tarfile.DIRTYPE
                        directory.mode = 0o755
                        target.addfile(directory)
                        names.add(str(parent))
                if item.name not in names:
                    target.addfile(item, archive.extractfile(item) if item.isfile() else None)
                    names.add(item.name)
        for name, contents, mode in (
            ('etc/k2-unlocked/minimal-linux', b'minimal-linux\n', 0o644),
            ('usr/libexec/k2-unlocked/storage-activate', (DEVELOPER / 'trial-storage').read_bytes(), 0o755),
        ):
            info = tarfile.TarInfo(name)
            info.mode = mode
            info.size = len(contents)
            target.addfile(info, io.BytesIO(contents))


def build(kernel, artifacts_root=None, overlay_compiler=None):
    version = release_version()
    artifacts = artifact_root(artifacts_root)
    variant = '-squashfs' if overlay_compiler else ''
    output = artifacts / 'developer-boot' / f'k2-linux-base-trial{variant}-{version}.zip'
    if output.exists() or output.is_symlink():
        raise ValueError('Developer boot ZIP already exists. Move it aside before rebuilding.')
    rootfs, platform = read_rootfs(artifacts / 'platform', 'k2-base-system', version)
    kernel_manifest = json.loads((kernel / 'manifest.json').read_text())
    release_builder = runpy.run_path(str(ROOT / 'compatibility-check/build/release-package.py'))
    _, boot, _, release = release_builder['read_shared_kernel'](kernel)
    modules = kernel / 'modules.tar'
    config = kernel / 'kernel.config'
    if (digest(modules) != kernel_manifest['files']['modules.tar'] or
            digest(config) != kernel_manifest['files']['kernel.config'] or
            'CONFIG_CMDLINE_FORCE=y' in config.read_text().splitlines() or
            kernel_manifest.get('initramfs_sha256') is not None):
        raise ValueError('Developer image needs matching modules and a shared kernel that uses bootloader root arguments')
    if overlay_compiler and not {'CONFIG_BLK_DEV_LOOP=y', 'CONFIG_SQUASHFS_ZSTD=y',
                                 'CONFIG_OVERLAY_FS=y', 'CONFIG_DEVTMPFS_MOUNT=y'} <= set(config.read_text().splitlines()):
        raise ValueError('Use a current shared kernel with built-in loop, Zstd SquashFS, OverlayFS, and devtmpfs support')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.trial-', dir=output.parent) as directory:
        work = Path(directory)
        staged = work / 'image'
        staged.mkdir(mode=0o700)
        tar = work / 'rootfs.tar'
        build_rootfs(rootfs, modules, tar)
        image = staged / 'rootfs.ext4'
        layout = {}
        if overlay_compiler:
            layout = build_slot_rootfs(tar, image, overlay_compiler)
        else:
            with image.open('xb') as stream:
                stream.truncate(300 * 1024 * 1024)
            subprocess.run(['mke2fs', '-q', '-F', '-t', 'ext4', '-m', '0', '-d', str(tar), str(image)], check=True)
            subprocess.run(['e2fsck', '-fn', str(image)], check=True, capture_output=True)
        (staged / 'boot.img').write_bytes(boot)
        manifest = dict(schema=1, profile='minimal-linux', platform_version=version, kernel_release=release, **layout,
                        platform_rootfs_sha256=platform['artifacts']['rootfs.tar']['sha256'],
                        files={name: digest(staged / name) for name in ('boot.img', 'rootfs.ext4')})
        (staged / 'minimal-image.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
        shutil.copyfile(DEVELOPER / 'stage-once.py', staged / 'stage-once.py')
        support = staged / 'support'
        support.mkdir(mode=0o700)
        sources = [DEVELOPER / 'stock_wifi.py', BOOT_TOOL, TEMPLATE]
        sources.extend(ROOT / 'shared' / name for name in
                       ('baseline.py', 'pair_storage.py', 'pair_transaction.py', 'stock_helpers.py'))
        for source in sources:
            shutil.copyfile(source, support / source.name)
            (support / source.name).chmod(0o600)
        for path in staged.iterdir():
            if path.is_file():
                path.chmod(0o600)
        manifest_sha256 = digest(staged / 'minimal-image.json')
        package = work / output.name
        with zipfile.ZipFile(package, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(staged.rglob('*')):
                archive.write(path, path.relative_to(staged))
        package.chmod(0o600)
        output.hardlink_to(package)
    print(f'Developer boot ZIP: {output}')
    print(f'Manifest SHA-256: {manifest_sha256}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts-root', type=Path, help='Override the parent of the version directories')
    parser.add_argument('--kernel', type=Path, required=True, help='Shared kernel artifacts')
    parser.add_argument('--squashfs', action='store_true',
                        help='Use a compressed base and a 128 MiB slot-local writable layer')
    parser.add_argument('--cc', type=Path, help='ARM musl compiler required by --squashfs')
    args = parser.parse_args()
    if args.squashfs and args.cc is None:
        parser.error('--squashfs requires --cc')
    if args.cc is not None and not args.squashfs:
        parser.error('--cc requires --squashfs')
    try:
        build(args.kernel, args.artifacts_root, args.cc)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, tarfile.TarError) as error:
        parser.exit(1, f'Developer Boot build failed: {error}\n')


if __name__ == '__main__':
    main()
