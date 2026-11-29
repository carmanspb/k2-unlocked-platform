#!/usr/bin/env python3
"""Build a pinned, credential-free ARM rootfs; never install it on a printer."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import shlex
import struct
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[2]
VERSION = '2025.02.20'
SHA256 = 'fa79fa606387b3d485a6cfd30eb2302b2cc30775ffb668f2a1269ff4c9674b6b'
URL = 'https://buildroot.org/downloads/buildroot-' + VERSION + '.tar.xz'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_filter(member, destination):
    # Target skeletons legitimately contain absolute symlinks. tar_filter still
    # rejects extraction paths that escape, including traversal through links.
    if not (member.isfile() or member.isdir() or member.issym()):
        raise ValueError('Unsupported source archive entry')
    prefix = 'buildroot-' + VERSION
    if not (member.name.startswith(prefix + '/') or (member.name == prefix and member.isdir())):
        raise ValueError('Unexpected Buildroot source directory')
    return tarfile.tar_filter(member, destination).replace(uid=None, gid=None, uname=None, gname=None)


def inputs(profile='kernel-test'):
    if profile not in ('kernel-test',):
        raise ValueError('Unknown rootfs build profile')
    paths = [ROOT / 'scripts/build/build-rootfs.py'] + sorted((ROOT / 'rootfs').rglob('*'))
    return source_inputs(paths, profile)


def source_inputs(paths, profile):
    result = {}
    for path in paths:
        if not path.is_file() or '__pycache__' in path.parts or path.suffix == '.pyc':
            continue
        relative = path.relative_to(ROOT).as_posix()
        if relative == 'rootfs/README.md' or path.suffix == '.md':
            continue
        if relative.startswith('rootfs/profiles/') and not relative.startswith('rootfs/profiles/' + profile + '/'):
            continue
        result[relative] = digest(path)
    return result


BUSYBOX_FRAGMENT = 'rootfs/profiles/kernel-test/busybox.fragment'
POST_BUILD = 'rootfs/hooks/post-build'
LIBNL_HOOK = 'rootfs/hooks/libnl-no-rpath.py'
DROPBEAR_OPTIONS = 'rootfs/configs/dropbear.localoptions.h'
REQUIRED_APPLETS = {'CONFIG_BLOCKDEV=y', 'CONFIG_STAT=y', 'CONFIG_FEATURE_STAT_FORMAT=y', 'CONFIG_TIMEOUT=y'}


def check_busybox_fragment(text):
    settings = {line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')}
    if settings != REQUIRED_APPLETS:
        raise ValueError('BusyBox fragment may only enable the reviewed required applets')


def reusable(saved, expected):
    if saved.get('schema') != expected['schema'] or saved.get('source_sha256') != expected['source_sha256']:
        return False
    relocated = {'scripts/build-rootfs.py': 'scripts/build/build-rootfs.py',
                 'scripts/libnl-no-rpath.py': LIBNL_HOOK, 'rootfs/post-build': POST_BUILD}
    old = {relocated.get(key, key): value for key, value in saved.get('inputs', {}).items()}
    new = expected['inputs']
    # Buildroot can recopy edited existing overlay files during finalization.
    # Reject profile/package changes and overlay additions/deletions: incremental
    # package removal otherwise leaves stale target files in a reused tree.
    if saved.get('profile', 'kernel-test') != expected.get('profile', 'kernel-test'):
        return False
    overlay = 'rootfs/profiles/' + expected.get('profile', 'kernel-test') + '/overlay/'
    if {k for k in old if k.startswith(overlay)} != {k for k in new if k.startswith(overlay)}:
        return False
    if (BUSYBOX_FRAGMENT in old) != (BUSYBOX_FRAGMENT in new):
        return False
    def immutable(values):
        # Cleanup is reapplied during finalization; a changed libnl hook clears
        # that package below. Other package/profile inputs remain immutable.
        return {k: v for k, v in values.items() if k not in ('scripts/build/build-rootfs.py', BUSYBOX_FRAGMENT, POST_BUILD, LIBNL_HOOK, DROPBEAR_OPTIONS) and not k.startswith(overlay)}
    return immutable(old) == immutable(new)


def check_config(text):
    enabled = {line.split('=', 1)[0] for line in text.splitlines() if line.endswith('=y')}
    required = {'BR2_arm', 'BR2_cortex_a7', 'BR2_ARM_EABIHF', 'BR2_REPRODUCIBLE',
                'BR2_DOWNLOAD_FORCE_CHECK_HASHES', 'BR2_PACKAGE_DROPBEAR',
                'BR2_PACKAGE_IW', 'BR2_PACKAGE_WIRELESS_REGDB', 'BR2_PACKAGE_WPA_SUPPLICANT',
                'BR2_PACKAGE_WPA_SUPPLICANT_NL80211', 'BR2_TARGET_ROOTFS_SQUASHFS4_GZIP'}
    forbidden = {'BR2_LINUX_KERNEL', 'BR2_TARGET_UBOOT', 'BR2_TARGET_ENABLE_ROOT_LOGIN',
                 'BR2_TARGET_GENERIC_GETTY', 'BR2_INIT_SYSTEMD'}
    if not required <= enabled or forbidden & enabled:
        raise ValueError('Resolved rootfs configuration violates the minimal profile')


def check_arm(path):
    data = path.read_bytes()
    if len(data) < 52 or data[:6] != b'\x7fELF\x01\x01' or struct.unpack_from('<H', data, 18)[0] != 40:
        raise ValueError('Expected a little-endian ARM32 executable')


def portable_config(text):
    # Buildroot records its external tree and defconfig as absolute host paths.
    # This is a reference artifact; the builder regenerates the working config.
    text = text.replace(str(ROOT), '${PLATFORM_ROOT}')
    for prefix in ('/home/', '/Users/'):
        if prefix in text:
            raise ValueError('Unexpected developer-PC path in resolved configuration')
    return text


def check_export(path, forbidden_paths):
    needles = [os.fsencode(str(p.resolve())) for p in forbidden_paths]
    overlap = max(map(len, needles)) - 1
    with tarfile.open(path) as archive:
        for member in archive:
            if member.name.endswith('-gdb.py'):
                raise ValueError('Host-only debugger helper remains in the exported rootfs')
            if any(needle in os.fsencode(member.name) or needle in os.fsencode(member.linkname) for needle in needles):
                raise ValueError('Build-host path remains in exported rootfs metadata')
            if member.isfile():
                with archive.extractfile(member) as source:
                    previous = b''
                    while chunk := source.read(1024 * 1024):
                        data = previous + chunk
                        if any(needle in data for needle in needles):
                            raise ValueError('Build-host path remains in the exported rootfs')
                        previous = data[-overlap:] if overlap else b''


def build(args):
    profile = getattr(args, 'profile', 'kernel-test')
    if digest(args.archive) != SHA256:
        raise ValueError('Buildroot source checksum mismatch')
    check_busybox_fragment((ROOT / BUSYBOX_FRAGMENT).read_text())
    options = {line.strip() for line in (ROOT / DROPBEAR_OPTIONS).read_text().splitlines()
               if line.strip() and not line.strip().startswith('/*')}
    if options != {'#define DROPBEAR_SVR_PASSWORD_AUTH 1', '#define DROPBEAR_SVR_PUBKEY_AUTH 0',
                   '#define DROPBEAR_SK_KEYS 0'}:
        raise ValueError('Dropbear must use password authentication without public-key login')
    output = args.output.resolve()
    rebuild_busybox = False
    rebuild_libnl = False
    rebuild_dropbear = False
    marker = output / '.k2-rootfs.json'
    expected = {'schema': 1, 'profile': profile, 'source_sha256': SHA256, 'inputs': inputs(profile)}
    if output.exists() and any(output.iterdir()):
        saved = json.loads(marker.read_text()) if marker.is_file() else {}
        if not args.reuse or not marker.is_file() or not reusable(saved, expected):
            raise ValueError('Use a fresh directory or a compatible marked build with --reuse')
        rebuild_busybox = saved['inputs'].get(BUSYBOX_FRAGMENT) != expected['inputs'].get(BUSYBOX_FRAGMENT)
        previous_hook = saved['inputs'].get(LIBNL_HOOK, saved['inputs'].get('scripts/libnl-no-rpath.py'))
        rebuild_libnl = previous_hook != expected['inputs'].get(LIBNL_HOOK)
        rebuild_dropbear = saved['inputs'].get(DROPBEAR_OPTIONS) != expected['inputs'].get(DROPBEAR_OPTIONS)
    else:
        output.mkdir(parents=True, exist_ok=True)
        with tarfile.open(args.archive, 'r:xz') as archive:
            archive.extractall(output, filter=source_filter)
        marker.write_text(json.dumps(expected, indent=2, sort_keys=True) + '\n')
    source = output / ('buildroot-' + VERSION)
    previous_manifest = output / 'artifacts/manifest.json'
    if previous_manifest.exists() or previous_manifest.is_symlink():
        previous_manifest.unlink()
    obj = output / 'build'
    downloads = args.downloads.resolve()
    downloads.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, SOURCE_DATE_EPOCH='0', LC_ALL='C', TZ='UTC')
    make = ['make', '-C', str(source), 'O=' + str(obj), 'BR2_EXTERNAL=' + str(ROOT / 'rootfs'),
            'BR2_DL_DIR=' + str(downloads), 'BR2_VERSION_FULL=' + VERSION, 'BR2_JLEVEL=' + str(args.jobs),
            'BR2_ROOTFS_POST_BUILD_SCRIPT=' + str(ROOT / POST_BUILD),
            'BR2_PACKAGE_DROPBEAR_LOCALOPTIONS_FILE=' + str(ROOT / DROPBEAR_OPTIONS),
            'LIBNL_POST_CONFIGURE_HOOKS+=K2_LIBNL_NO_RPATH',
            'K2_LIBNL_NO_RPATH=' + shlex.join(['python3', str(ROOT / LIBNL_HOOK)]) + ' "$(@D)/libtool"']
    subprocess.run(make + ['BR2_DEFCONFIG=' + str(ROOT / 'rootfs/profiles/kernel-test/defconfig'), 'defconfig'], env=env, check=True)
    check_config((obj / '.config').read_text())
    if rebuild_busybox:
        subprocess.run(make + ['busybox-dirclean'], env=env, check=True)
    if rebuild_libnl:
        subprocess.run(make + ['libnl-dirclean'], env=env, check=True)
    if rebuild_dropbear:
        subprocess.run(make + ['dropbear-dirclean'], env=env, check=True)
    subprocess.run(make + ['all'], env=env, check=True)
    check_arm(obj / 'target/usr/sbin/dropbear')
    if not REQUIRED_APPLETS <= set((obj / 'build/busybox-1.37.0/.config').read_text().splitlines()):
        raise ValueError('BusyBox lacks required storage or SSH permission guards')
    check_export(obj / 'images/rootfs.tar', (ROOT, output))
    artifacts = output / 'artifacts'
    artifacts.mkdir(exist_ok=True)
    names = ['rootfs.squashfs', 'rootfs.tar']
    for name in names:
        shutil.copyfile(obj / 'images' / name, artifacts / name)
    (artifacts / 'buildroot.config').write_text(portable_config((obj / '.config').read_text()))
    manifest = dict(expected, buildroot_version=VERSION, source_url=URL,
                    profile='k2-minimal-ssh', contains_printer_identity=False,
                    build_profile=profile,
                    hardware_qualified=False, installable=False,
                    scope='Base userspace only; private provisioning, matching kernel and trial recovery require qualification.',
                    artifacts={name: {'sha256': digest(artifacts / name), 'bytes': (artifacts / name).stat().st_size}
                               for name in names + ['buildroot.config']})
    (artifacts / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    marker.write_text(json.dumps(expected, indent=2, sort_keys=True) + '\n')
    print('Built minimal ARM rootfs; no printer contacted or firmware installed.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--profile', choices=('kernel-test',), default='kernel-test',
                        help='Userspace build profile (default preserves the diagnostic workflow)')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--downloads', type=Path, default=ROOT / 'work/downloads/buildroot')
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--reuse', action='store_true')
    args = parser.parse_args()
    if not 1 <= args.jobs <= 16:
        parser.error('jobs must be between 1 and 16')
    try:
        build(args)
    except (OSError, ValueError, subprocess.SubprocessError, tarfile.TarError) as error:
        parser.exit(1, 'Rootfs build failed: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
