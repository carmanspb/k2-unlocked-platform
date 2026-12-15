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
from platform_services import BOOT_ENV_CONFIG, firmware_only_paths
from service_package import DATA_LAYOUT, DEVELOPER_SERVICES, SPLASH, SPLASH_ASSET, service_digest, service_files
from slot_rootfs import build_slot_rootfs
from installer_bundle import README_TEXT, installer_source, switch_source, cleanup_source, export_licenses
DEVELOPER = ROOT / 'platform/slot-trial'
BOOT_TOOL = ROOT / 'platform/update/boot-selection'
TEMPLATE = ROOT / 'compatibility-check/runtime/stock-boot-template'


def developer_files(package, startup_report=False):
    files = service_files(package, (*DEVELOPER_SERVICES, SPLASH))
    services = (*DEVELOPER_SERVICES, 'k2-trial-storage', 'dropbear')
    # Mount and protect the slots before any service can write persistent state.
    config = {
        'k2-bootsplash': 'splash_mode=developer\ndeveloper_jobs=k2-network,k2-dev-wifi,dropbear\n',
        'k2-data-layout': 'rc_need=k2-trial-storage\nlayout_applications=""\nweb_selection=false\n',
        'k2-network': 'rc_need=k2-trial-storage\nssh_enabled=true\n',
        'networking': 'rc_after="k2-network k2-dev-wifi"\ncfgfile=/run/k2-unlocked/interfaces\n'
                      'start_pre() { /usr/libexec/k2-unlocked/network-ready "$cfgfile"; }\n',
    }
    for name, settings in config.items():
        path = f'etc/conf.d/{name}'
        original, mode = files.get(path, (b'', 0o644))
        files[path] = (original + b'\n' + settings.encode(), mode)
    # Developer Boot needs only the private inspection and SSH paths.
    inspection = {
        'directories': [
            {'path': '.k2-unlocked', 'mode': '0755'},
            {'path': '.k2-unlocked/system', 'mode': '0755'},
            {'path': '.k2-unlocked/system/platform', 'mode': '0755'},
            {'path': '.k2-unlocked/system/platform/private', 'mode': '0700'},
        ],
        'shared_directories': [],
        'links': [],
    }
    files.update({
        DATA_LAYOUT: ((json.dumps(inspection, indent=2) + '\n').encode(), 0o644),
        'etc/init.d/dropbear': ((DEVELOPER / 'dropbear').read_bytes(), 0o755),
        'etc/k2-unlocked/minimal-linux': (b'minimal-linux\n', 0o644),
        'etc/k2-unlocked/fw_env.config': (BOOT_ENV_CONFIG, 0o644),
        'usr/libexec/k2-unlocked/boot-selection': (BOOT_TOOL.read_bytes(), 0o755),
        'usr/libexec/k2-unlocked/pair_storage.py': ((ROOT / 'shared/pair_storage.py').read_bytes(), 0o644),
        'usr/libexec/k2-unlocked/pair_transaction.py': ((ROOT / 'shared/pair_transaction.py').read_bytes(), 0o644),
        'etc/k2-unlocked/network/interfaces': (b'auto lo\niface lo inet loopback\nauto eth0\niface eth0 inet dhcp\n', 0o644),
    })
    files['etc/init.d/k2-trial-storage'] = ((DEVELOPER / 'k2-trial-storage').read_bytes(), 0o755)
    files['usr/libexec/k2-unlocked/trial-storage'] = ((DEVELOPER / 'trial-storage').read_bytes(), 0o755)
    links = {f'etc/runlevels/default/{name}': f'/etc/init.d/{name}' for name in services}
    links[f'etc/runlevels/boot/{SPLASH}'] = f'/etc/init.d/{SPLASH}'
    if startup_report:
        files['etc/init.d/k2-trial-report'] = ((DEVELOPER / 'k2-trial-report').read_bytes(), 0o755)
        files['usr/libexec/k2-unlocked/trial-report'] = ((DEVELOPER / 'trial-report').read_bytes(), 0o755)
        links['etc/runlevels/boot/k2-trial-report'] = '/etc/init.d/k2-trial-report'
    return files, links


def copy_base_archive(base, target, names, files, startup_report):
    with tarfile.open(base) as archive:
        ready = next((item for item in archive.getmembers()
                      if item.name == 'usr/libexec/k2-unlocked/network-ready'), None)
        if ready is None or not ready.isfile() or not ready.mode & 0o111:
            raise ValueError('Platform archive is missing the executable network startup guard')
        excluded = firmware_only_paths() | {
            f'etc/conf.d/{SPLASH}', f'etc/init.d/{SPLASH}', f'etc/runlevels/boot/{SPLASH}',
            f'usr/sbin/{SPLASH}', SPLASH_ASSET, 'etc/init.d/dropbear',
        }
        for item in archive:
            if startup_report and item.name == 'etc/rc.conf':
                config = archive.extractfile(item).read()
                files[item.name] = (config + b'\nrc_logger="YES"\n', item.mode)
                continue
            if item.name == 'etc/k2-unlocked/default-root.sha512':
                files['etc/k2-unlocked/root-password.sha512'] = (archive.extractfile(item).read(), 0o600)
            if item.name in excluded:
                continue
            names.add(item.name)
            target.addfile(item, archive.extractfile(item) if item.isfile() else None)


def build_rootfs(base, modules, output, package, startup_report=False):
    files, links = developer_files(package, startup_report)
    names = set()
    with tarfile.open(output, 'w') as target:
        def add_parents(name):
            for parent in reversed(Path(name).parents):
                if parent != Path('.') and str(parent) not in names:
                    directory = tarfile.TarInfo(str(parent))
                    directory.type = tarfile.DIRTYPE
                    directory.mode = 0o755
                    target.addfile(directory)
                    names.add(str(parent))

        copy_base_archive(base, target, names, files, startup_report)
        if 'etc/k2-unlocked/root-password.sha512' not in files:
            raise ValueError('Platform archive is missing the initial Developer Boot SSH password hash')
        with tarfile.open(modules) as archive:
            for item in archive:
                if not item.name.startswith('lib/modules/'):
                    raise ValueError('Unexpected kernel module archive path')
                add_parents(item.name)
                if item.name not in names:
                    target.addfile(item, archive.extractfile(item) if item.isfile() else None)
                    names.add(item.name)
        # Append an overlay without extracting the parent, preserving its
        # numeric owners, permissions, and link metadata.
        for name in (*files, *links):
            add_parents(name)
            if name in names:
                raise ValueError(f'Developer overlay conflicts with Platform file: {name}')
            info = tarfile.TarInfo(name)
            if name in links:
                info.type = tarfile.SYMTYPE
                info.linkname = links[name]
                info.mode = 0o777
                target.addfile(info)
            else:
                contents, info.mode = files[name]
                info.size = len(contents)
                target.addfile(info, io.BytesIO(contents))
            names.add(name)


def build_trial_archive(directory, output, rootfs, modules, services_package, startup_report,
                        overlay_compiler, boot, version, release, services_sha256, platform):
    work = Path(directory)
    staged = work / 'image'
    staged.mkdir(mode=0o700)
    tar = work / 'rootfs.tar'
    build_rootfs(rootfs, modules, tar, services_package, startup_report)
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
    manifest = dict(schema=1, profile='minimal-linux', models=['k2-plus'], platform_version=version, kernel_release=release, **layout,
                    platform_services_sha256=services_sha256,
                    platform_rootfs_sha256=platform['artifacts']['rootfs.tar']['sha256'],
                    files={name: digest(staged / name) for name in ('boot.img', 'rootfs.ext4')})
    (staged / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    (staged / 'k2-install.py').write_text(installer_source())
    (staged / 'k2-switch.py').write_text(switch_source())
    (staged / 'k2-cleanup.py').write_text(cleanup_source())
    (staged / 'README.md').write_text(README_TEXT)
    export_licenses(tar, staged / 'licenses')
    for path in staged.iterdir():
        if path.is_file():
            path.chmod(0o600)
    manifest_sha256 = digest(staged / 'manifest.json')
    package = work / output.name
    with zipfile.ZipFile(package, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(staged.rglob('*')):
            archive.write(path, path.relative_to(staged))
    package.chmod(0o600)
    output.hardlink_to(package)
    return manifest_sha256


def build(kernel, services_package, artifacts_root=None, overlay_compiler=None, startup_report=False):
    version = release_version()
    artifacts = artifact_root(artifacts_root)
    variant = '-squashfs' if overlay_compiler else ''
    if startup_report:
        variant += '-startup-report'
    output = artifacts / 'developer-boot' / f'k2-linux-base-trial{variant}-{version}.zip'
    if output.exists() or output.is_symlink():
        raise ValueError('Developer boot ZIP already exists. Move it aside before rebuilding.')
    rootfs, platform = read_rootfs(artifacts / 'platform', 'k2-base-system', version)
    services_sha256 = service_digest(services_package)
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
        manifest_sha256 = build_trial_archive(
            directory, output, rootfs, modules, services_package, startup_report,
            overlay_compiler, boot, version, release, services_sha256, platform)
    print(f'Developer boot ZIP: {output}')
    print(f'Manifest SHA-256: {manifest_sha256}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifacts-root', type=Path, help='Override the parent of the version directories')
    parser.add_argument('--services-package', type=Path, required=True,
                        help='Pinned Platform Services Linux ARMv7 package')
    parser.add_argument('--kernel', type=Path, required=True, help='Shared kernel artifacts')
    parser.add_argument('--squashfs', action='store_true',
                        help='Use a compressed base and a dynamically sized slot-local writable layer')
    parser.add_argument('--cc', type=Path, help='ARM musl compiler required by --squashfs')
    parser.add_argument('--startup-report', action='store_true',
                        help='Record bounded startup diagnostics on verified UDISK')
    args = parser.parse_args()
    if args.squashfs and args.cc is None:
        parser.error('--squashfs requires --cc')
    if args.cc is not None and not args.squashfs:
        parser.error('--cc requires --squashfs')
    try:
        build(args.kernel, args.services_package, args.artifacts_root, args.cc, args.startup_report)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, tarfile.TarError) as error:
        parser.exit(1, f'Developer Boot build failed: {error}\n')


if __name__ == '__main__':
    main()
