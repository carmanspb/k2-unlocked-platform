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
PROFILES = {'kernel-test': 'k2-minimal-ssh', 'system': 'k2-base-system'}
SERVICE_SOURCES = ('services/platform/k2-service', 'services/platform/ssh-prepare')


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
    if profile not in PROFILES:
        raise ValueError('Unknown rootfs build profile')
    paths = [ROOT / 'scripts/build/build-rootfs.py'] + sorted((ROOT / 'rootfs').rglob('*'))
    if profile == 'system':
        paths += [ROOT / name for name in SERVICE_SOURCES]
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
STATE_CHECK_SOURCE = 'rootfs/profiles/system/native/state-check.c'
REQUIRED_APPLETS = {'CONFIG_BLOCKDEV=y', 'CONFIG_STAT=y', 'CONFIG_FEATURE_STAT_FORMAT=y', 'CONFIG_TIMEOUT=y'}
SYSTEM_APPLETS = {'CONFIG_NTPD=y', 'CONFIG_MDEV=y', 'CONFIG_FEATURE_MDEV_CONF=y',
    'CONFIG_AWK=y', 'CONFIG_CAT=y', 'CONFIG_CHMOD=y', 'CONFIG_CP=y', 'CONFIG_GREP=y',
    'CONFIG_ID=y', 'CONFIG_MKDIR=y', 'CONFIG_MV=y', 'CONFIG_OD=y', 'CONFIG_RM=y',
    'CONFIG_SLEEP=y', 'CONFIG_TR=y', 'CONFIG_UMOUNT=y', 'CONFIG_MOUNT=y', 'CONFIG_FEATURE_MOUNT_FLAGS=y',
    'CONFIG_MODPROBE=y', 'CONFIG_DEPMOD=y', 'CONFIG_IP=y', 'CONFIG_IPADDR=y',
    'CONFIG_IPLINK=y', 'CONFIG_IPROUTE=y', 'CONFIG_UDHCPC=y', 'CONFIG_FEATURE_UDHCPC_ARPING=y',
    'CONFIG_NSLOOKUP=y', 'CONFIG_NETSTAT=y', 'CONFIG_FEATURE_NETSTAT_WIDE=y',
    'CONFIG_FEATURE_NETSTAT_PRG=y', 'CONFIG_PING=y', 'CONFIG_WGET=y',
    'CONFIG_FEATURE_WGET_OPENSSL=y', 'CONFIG_SHA256SUM=y', 'CONFIG_FREE=y',
    'CONFIG_DF=y', 'CONFIG_DU=y', 'CONFIG_PS=y', 'CONFIG_TOP=y', 'CONFIG_LSUSB=y',
    'CONFIG_LSPCI=y', 'CONFIG_MOUNTPOINT=y', 'CONFIG_FLOCK=y', 'CONFIG_START_STOP_DAEMON=y',
    'CONFIG_SYSLOGD=y', 'CONFIG_FEATURE_ROTATE_LOGFILE=y', 'CONFIG_KLOGD=y', 'CONFIG_LOGGER=y',
    'CONFIG_LESS=y', 'CONFIG_UNZIP=y'}
SYSTEM_DISABLED = {'CONFIG_FEATURE_NTPD_SERVER=n', 'CONFIG_FEATURE_NTPD_CONF=n', 'CONFIG_FEATURE_WGET_HTTPS=n'}


def check_busybox_fragment(text, profile='kernel-test'):
    settings = {line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')}
    required = REQUIRED_APPLETS | SYSTEM_APPLETS | SYSTEM_DISABLED if profile == 'system' else REQUIRED_APPLETS
    if settings != required:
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
    fragment = 'rootfs/profiles/' + expected.get('profile', 'kernel-test') + '/busybox.fragment'
    if (fragment in old) != (fragment in new):
        return False
    native = STATE_CHECK_SOURCE if expected.get('profile') == 'system' else None
    if native in old and native not in new:
        return False
    def immutable(values):
        # Cleanup is reapplied during finalization; a changed libnl hook clears
        # that package below. The native helper is always recompiled. Other
        # package/profile inputs remain immutable.
        finalized = SERVICE_SOURCES if expected.get('profile') == 'system' else ()
        return {k: v for k, v in values.items() if k not in ('scripts/build/build-rootfs.py', fragment, POST_BUILD, LIBNL_HOOK, DROPBEAR_OPTIONS, native, *finalized) and not k.startswith(overlay)}
    return immutable(old) == immutable(new)


def check_config(text, profile='kernel-test'):
    if profile not in PROFILES:
        raise ValueError('Unknown rootfs build profile')
    enabled = {line.split('=', 1)[0] for line in text.splitlines() if line.endswith('=y')}
    required = {'BR2_arm', 'BR2_cortex_a7', 'BR2_ARM_EABIHF', 'BR2_REPRODUCIBLE',
                'BR2_DOWNLOAD_FORCE_CHECK_HASHES', 'BR2_PACKAGE_DROPBEAR',
                'BR2_INIT_BUSYBOX', 'BR2_ROOTFS_DEVICE_CREATION_DYNAMIC_DEVTMPFS',
                'BR2_PACKAGE_IW', 'BR2_PACKAGE_WIRELESS_REGDB', 'BR2_PACKAGE_WPA_SUPPLICANT',
                'BR2_PACKAGE_WPA_SUPPLICANT_NL80211', 'BR2_TARGET_ROOTFS_SQUASHFS4_GZIP'}
    forbidden = {'BR2_LINUX_KERNEL', 'BR2_TARGET_UBOOT', 'BR2_TARGET_ENABLE_ROOT_LOGIN',
                 'BR2_TARGET_GENERIC_GETTY', 'BR2_INIT_SYSTEMD', 'BR2_PACKAGE_SUDO',
                 'BR2_PACKAGE_OPENSSH', 'BR2_PACKAGE_LINUX_PAM'}
    if profile == 'system':
        required |= {'BR2_PACKAGE_NANO', 'BR2_PACKAGE_ZIP', 'BR2_PACKAGE_LIBCURL', 'BR2_PACKAGE_LIBCURL_CURL',
                     'BR2_PACKAGE_OPENSSL', 'BR2_PACKAGE_LIBOPENSSL_BIN',
                     'BR2_PACKAGE_LIBCURL_OPENSSL', 'BR2_PACKAGE_CA_CERTIFICATES'}
        forbidden |= {'BR2_PACKAGE_LIBOPENSSL_UNSECURE'}
    expected_overlay = '/profiles/' + profile + '/overlay"'
    if expected_overlay not in text:
        raise ValueError('Rootfs overlay does not match the selected profile')
    if not required <= enabled or forbidden & enabled:
        raise ValueError('Resolved rootfs configuration violates the minimal profile')


def check_profile_export(path, profile):
    """Check actual exported contents, rather than relying on package settings."""
    with tarfile.open(path) as archive:
        entries = {item.name.removeprefix('./'): item for item in archive}
        required = 'usr/sbin/k2-platform-init' if profile == 'system' else 'usr/sbin/k2-minimal-init'
        if required not in entries or not entries[required].isfile():
            raise ValueError('Profile startup is missing from rootfs')
        if profile == 'system':
            if any(name.startswith('etc/init.d/') and not entry.isdir() for name, entry in entries.items()):
                raise ValueError('Packaged rcS service definitions conflict with platform service ownership')
            forbidden = ('k2-minimal-', 'k2-slotlog', 'kernel-test', 'k2-diagnostic')
            if any(any(part.startswith(forbidden) for part in name.split('/')) for name in entries):
                raise ValueError('Diagnostic payload leaked into system rootfs')
            tools = ('usr/bin/nano', 'usr/bin/less', 'usr/bin/zip', 'usr/bin/unzip', 'usr/bin/curl',
                     'usr/bin/openssl', 'etc/ssl/certs/ca-certificates.crt',
                     'usr/libexec/k2-platform/state-check', 'usr/libexec/k2-platform/ssh-prepare',
                     'usr/sbin/k2-service')
            if 'usr/libexec/k2-platform/storage-activate' in entries:
                raise ValueError('Distribution storage activation does not belong in generic platform artifacts')
            if any(name not in entries or not (entries[name].isfile() or entries[name].issym()) for name in tools):
                raise ValueError('Base system lacks a required tool or CA bundle')
        elif 'usr/sbin/k2-platform-init' in entries:
            raise ValueError('Normal system startup leaked into diagnostic rootfs')
        for name, entry in entries.items():
            leaf = name.rsplit('/', 1)[-1]
            if (leaf in ('authorized_keys', 'ssh_password_hash', 'root-password.sha512') or
                    (leaf.startswith('ssh_host_') and leaf.endswith('_key')) or
                    (leaf.startswith('dropbear_') and leaf.endswith('_host_key'))):
                raise ValueError('Generic rootfs contains private SSH provisioning')
        shadow = entries.get('etc/shadow')
        if shadow is None or not shadow.isfile():
            raise ValueError('Generic rootfs lacks its locked shadow database')
        accounts = [line.split(':') for line in archive.extractfile(shadow).read().decode().splitlines()]
        if any(len(fields) != 9 or not fields[1].startswith(('!', '*')) for fields in accounts):
            raise ValueError('Generic rootfs must not contain usable account passwords')
        roots = [fields[1] for fields in accounts if fields[0] == 'root']
        if len(roots) != 1 or not roots[0].startswith(('!', '*')):
            raise ValueError('Generic root login must remain locked until private provisioning')
        passwd = entries.get('etc/passwd')
        if passwd is None or not passwd.isfile():
            raise ValueError('Generic rootfs lacks its account database')
        users = [line.split(':') for line in archive.extractfile(passwd).read().decode().splitlines()]
        if (any(len(fields) != 7 for fields in users) or
                [fields[0] for fields in users if fields[2] == '0'] != ['root'] or
                any(fields[0] != 'root' and fields[6] not in
                    ('/bin/false', '/usr/bin/false', '/sbin/nologin', '/usr/sbin/nologin', '/bin/sync') for fields in users)):
            raise ValueError('Only root may have an interactive account; service identities must be noninteractive')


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
    if profile not in PROFILES:
        raise ValueError('Unknown rootfs build profile')
    if digest(args.archive) != SHA256:
        raise ValueError('Buildroot source checksum mismatch')
    fragment = 'rootfs/profiles/' + profile + '/busybox.fragment'
    check_busybox_fragment((ROOT / fragment).read_text(), profile)
    options = {line.strip() for line in (ROOT / DROPBEAR_OPTIONS).read_text().splitlines()
               if line.strip() and not line.strip().startswith('/*')}
    if options != {'#define DROPBEAR_SVR_PASSWORD_AUTH 1', '#define DROPBEAR_SVR_PUBKEY_AUTH 0',
                   '#define DROPBEAR_SK_KEYS 0', '#define DROPBEAR_SVR_MULTIUSER 0'}:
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
        rebuild_busybox = saved['inputs'].get(fragment) != expected['inputs'].get(fragment)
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
    subprocess.run(make + ['BR2_DEFCONFIG=' + str(ROOT / 'rootfs/profiles' / profile / 'defconfig'), 'defconfig'], env=env, check=True)
    check_config((obj / '.config').read_text(), profile)
    if rebuild_busybox:
        subprocess.run(make + ['busybox-dirclean'], env=env, check=True)
    if rebuild_libnl:
        subprocess.run(make + ['libnl-dirclean'], env=env, check=True)
    if rebuild_dropbear:
        subprocess.run(make + ['dropbear-dirclean'], env=env, check=True)
    subprocess.run(make + ['all'], env=env, check=True)
    check_arm(obj / 'target/usr/sbin/dropbear')
    if profile == 'system':
        check_arm(obj / 'target/usr/libexec/k2-platform/state-check')
    applets = REQUIRED_APPLETS | SYSTEM_APPLETS if profile == 'system' else REQUIRED_APPLETS
    busybox = set((obj / 'build/busybox-1.37.0/.config').read_text().splitlines())
    if not applets <= busybox:
        raise ValueError('BusyBox lacks required storage or SSH permission guards')
    if profile == 'system' and any(setting.replace('=n', '=y') in busybox for setting in SYSTEM_DISABLED):
        raise ValueError('BusyBox enabled a forbidden base-system feature')
    check_export(obj / 'images/rootfs.tar', (ROOT, output))
    check_profile_export(obj / 'images/rootfs.tar', profile)
    if inputs(profile) != expected['inputs']:
        raise ValueError('Platform sources changed during the build; no artifacts were published')
    artifacts = output / 'artifacts'
    artifacts.mkdir(exist_ok=True)
    names = ['rootfs.squashfs', 'rootfs.tar']
    for name in names:
        shutil.copyfile(obj / 'images' / name, artifacts / name)
    (artifacts / 'buildroot.config').write_text(portable_config((obj / '.config').read_text()))
    manifest = dict(expected, buildroot_version=VERSION, source_url=URL,
                    profile=PROFILES[profile], contains_printer_identity=False,
                    contains_credentials=False,
                    build_profile=profile,
                    hardware_qualified=False, installable=False,
                    scope=('Restricted diagnostic userspace; private provisioning, matching kernel and trial recovery require qualification.'
                           if profile == 'kernel-test' else
                           'OS foundation only; distribution storage activation, matching kernel and installation require qualification.'),
                    artifacts={name: {'sha256': digest(artifacts / name), 'bytes': (artifacts / name).stat().st_size}
                               for name in names + ['buildroot.config']})
    (artifacts / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    marker.write_text(json.dumps(expected, indent=2, sort_keys=True) + '\n')
    print('Built ' + profile + ' ARM rootfs; no printer contacted or firmware installed.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--profile', choices=tuple(PROFILES), default='kernel-test',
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
