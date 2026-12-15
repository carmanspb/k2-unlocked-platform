#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Assemble the locked Alpine ARMv7 userspace locally; never contact a printer."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent / 'support'), str(ROOT / 'shared')]
from build_cache import cached
from media_runtime import install_runtime
from rootfs_layers import artifact_root, digest, release_version, publish_rootfs
from rootfs_tree import (
    add_application_accounts, development_headers, export_tar, extract_base, installed_packages,
    validate_target, venv_build_files, SFTP_SERVER,
)

from runtime_contents import unwanted_runtime_files, validate_runtime_archive

LOCK = ROOT / 'platform/rootfs/profiles/system/alpine.lock.json'
MEDIA_LOCK = ROOT / 'platform/rootfs/profiles/system/media-runtime.lock.json'
PYTHON_LOCK = ROOT / 'platform/rootfs/profiles/system/python-inputs.lock.json'
PYTHON_PROBE = '''import ctypes,hashlib,io,json,sqlite3,ssl,struct,sys,sysconfig,threading,venv,zipfile
from zoneinfo import ZoneInfo
libraries = ('libgfortran.so.5', 'libjpeg.so.8', 'libopenblas.so.3', 'libsodium.so.26')
for library in libraries:
    ctypes.CDLL(library)
ZoneInfo('America/Detroit')
import numpy
from scipy.linalg import norm
from PIL import Image
import tornado.web, yaml, zeroconf
from typing_extensions import TypeIs
assert norm(numpy.asarray([3.0, 4.0], dtype=numpy.float64)) == 5.0
image=io.BytesIO()
Image.new('RGB',(1,1)).save(image,format='JPEG')
assert Image.open(image).size == (1,1)
assert yaml.safe_load('enabled: true') == {'enabled': True}
data=io.BytesIO()
with zipfile.ZipFile(data,'w',compression=zipfile.ZIP_DEFLATED) as archive:
    item=zipfile.ZipInfo('probe',(1980,1,1,0,0,0))
    item.compress_type=zipfile.ZIP_DEFLATED
    archive.writestr(item,'k2-platform')
with zipfile.ZipFile(data) as archive:
    assert archive.read('probe')==b'k2-platform'
with sqlite3.connect(':memory:') as database:
    assert database.execute('select 1').fetchone()==(1,)
completed=[]
worker=threading.Thread(target=lambda:completed.append(True))
worker.start();worker.join();assert completed==[True]
context=ssl.create_default_context()
assert context.verify_mode==ssl.CERT_REQUIRED and context.check_hostname
assert context.cert_store_stats()['x509_ca']>0
print(json.dumps({'version':'.'.join(map(str,sys.version_info[:3])),
                  'abi':sysconfig.get_config_var('SOABI'),'pointer_bytes':struct.calcsize('P'),
                  'gil_disabled':sysconfig.get_config_var('Py_GIL_DISABLED'),
                  'openssl':ssl.OPENSSL_VERSION,'zip_sqlite_threads_tls_checked':True,
                  'native_libraries_checked':libraries,'tzdata_checked':True,
                  'scientific_stack_checked':True,'moonraker_apks_checked':True}))
'''


def source_inputs():
    paths = [Path(__file__).resolve(),
             ROOT / 'shared/build_identity.py', ROOT / 'shared/build_cache.py',
             LOCK, MEDIA_LOCK, PYTHON_LOCK, PYTHON_LOCK.with_name('python-build-apks.lock.json')]
    paths.extend(Path(__file__).resolve().parent / 'support' / name for name in
                 ('rootfs_layers.py', 'rootfs_tree.py', 'runtime_python.py', 'runtime_contents.py', 'media_runtime.py'))
    paths.extend(sorted(MEDIA_LOCK.with_name('media-licenses').iterdir()))
    return {path.relative_to(ROOT).as_posix(): digest(path) for path in paths}


def read_lock(path):
    lock = json.loads(path.read_text())
    if (lock.get('schema') != 1 or lock.get('distribution') != 'alpine' or
            lock.get('arch') != 'armv7' or not re.fullmatch(r'v3\.\d+', lock.get('branch', ''))):
        raise ValueError('Expected an Alpine ARMv7 package lock')
    names = set()
    for item in [lock['base'], *lock['packages']]:
        if (not re.fullmatch(r'[A-Za-z0-9_.+\-]+', item['file']) or
                not re.fullmatch(r'[0-9a-f]{64}', item['sha256']) or
                not item['url'].startswith('https://dl-cdn.alpinelinux.org/alpine/' + lock['branch'] + '/') or
                not item['url'].endswith('/' + item['file'])):
            raise ValueError('Invalid locked input')
    for item in lock['packages']:
        if item['arch'] not in ('armv7', 'noarch') or item['name'] in names:
            raise ValueError('Duplicate package or incompatible architecture')
        if item['file'] != item['name'] + '-' + item['version'] + '.apk':
            raise ValueError('Package filename differs from its identity')
        names.add(item['name'])
    if not set(lock['requested']) <= names:
        raise ValueError('Requested package missing from closure')
    if {'sudo', 'openssh', 'linux-lts', 'linux-virt', 'systemd', 'busybox-suid',
        'gcc', 'g++', 'build-base', 'python3-dev', 'py3-pip', 'py3-virtualenv'} & names:
        raise ValueError('Unexpected privileged package, init system or distribution kernel')
    return lock


def check_python_runtime(info, lock):
    version = next(item['version'].split('-r')[0] for item in lock['packages'] if item['name'] == 'python3')
    abi = 'cpython-' + ''.join(version.split('.')[:2]) + '-arm-linux-musleabihf'
    if (info.get('version') != version or info.get('abi') != abi or
            info.get('pointer_bytes') != 4 or info.get('gil_disabled') not in (None, 0) or
            info.get('zip_sqlite_threads_tls_checked') is not True):
        raise ValueError('Python runtime differs from the qualified ARMv7 ABI')


def guest_command(proot, qemu, target, cache, argv, extra_binds=()):
    # No host network configuration, sysfs, block devices or printer paths are bound.
    return [str(proot), '-0', '-r', str(target), '-q', str(qemu),
            '-b', '/dev/null', '-b', '/dev/urandom', '-b', '/dev/random',
            '-b', str(cache) + ':/packages',
            *(part for directory, mount in extra_binds for part in ('-b', str(directory) + ':' + mount)),
            '-w', '/', *argv]


def finish_base_bootstrap(proot, qemu, target, cache, packages, env):
    # The official container minirootfs can omit BusyBox's account-creation hook.
    # Re-adding the identical installed APK does not rerun that hook. Execute the
    # pinned package's own idempotent post-install script, rather than duplicating
    # Alpine's account allocation policy here.
    package = next(path for path in packages if re.fullmatch(r'busybox-[0-9].*\.apk', path.name))
    with tarfile.open(package) as archive:
        script = archive.extractfile('.post-install').read()
    subprocess.run(guest_command(proot, qemu, target, cache, ['/bin/sh', '-s']),
                   input=script, env=env, check=True, timeout=30)


def pinned_world(packages):
    return {f'{name}={version}' for name, version in packages.items()}


def configure_alpine(target, world=None):
    (target / 'etc/nginx/http.d/default.conf').unlink(missing_ok=True)
    shadow = target / 'etc/shadow'
    rows = []
    for line in shadow.read_text().splitlines():
        fields = line.split(':')
        if len(fields) != 9:
            raise ValueError('Invalid packaged shadow database')
        fields[1], fields[2] = '!', '0'
        rows.append(':'.join(fields))
    shadow.write_text('\n'.join(rows) + '\n')
    shadow.chmod(0o600)
    passwd = target / 'etc/passwd'
    rows = []
    for line in passwd.read_text().splitlines():
        fields = line.split(':')
        if len(fields) != 7 or (fields[2] == '0' and fields[0] != 'root'):
            raise ValueError('Unexpected packaged account')
        if fields[0] != 'root':
            fields[6] = '/sbin/nologin'
        rows.append(':'.join(fields))
    passwd.write_text('\n'.join(rows) + '\n')
    add_application_accounts(target)
    for name in ('passwd-', 'shadow-', 'group-', 'gshadow-'):
        (target / 'etc' / name).unlink(missing_ok=True)
    # apk's build-time transaction log contains wall-clock timestamps. Runtime
    # transactions will create their own log on the configured writable storage.
    (target / 'var/log/apk.log').unlink(missing_ok=True)
    if world is not None:
        # Installing explicit APK files creates checksum constraints for every
        # dependency. Replace them with exact version constraints for the whole
        # shipped package set. K2 feed and user packages can enter world later.
        (target / 'etc/apk/world').write_text('\n'.join(sorted(world)) + '\n')

def bootstrap_target(args, lock, output, cache):
    base = cached(lock['base'], cache, args.fetch)
    packages = [cached(item, cache, args.fetch) for item in lock['packages']]
    proot, qemu = args.proot.resolve(), args.qemu.resolve()
    if not proot.is_file() or not qemu.is_file():
        raise ValueError('Provide host PRoot and qemu-arm executables')
    target = output / 'target'
    target.mkdir(parents=True)
    extract_base(base, target)
    expected_packages = installed_packages(target)
    expected_packages.update({item['name']: item['version'] for item in lock['packages']})
    env = dict(os.environ, PROOT_NO_SECCOMP='1', LC_ALL='C', TZ='UTC', SOURCE_DATE_EPOCH='0',
               OPENBLAS_NUM_THREADS='1')
    # Use only locked local package files; package signatures are verified against
    # the keys in the checksum-verified official minirootfs. Run actual ARM package
    # scripts/triggers so accounts, links and certificates match installed packages.
    command = guest_command(proot, qemu, target, cache, [
        '/sbin/apk', '--no-network', '--no-cache', '--repositories-file', '/dev/null',
        # The staging filesystem may be RAM-backed. Its installed state is
        # exported below, so it does not rely on apk's reboot-time cache.
        'add', '--force-non-repository', *('/packages/' + path.name for path in packages)])
    subprocess.run(command, env=env, check=True, timeout=600)
    finish_base_bootstrap(proot, qemu, target, cache, packages, env)
    # Keep the firmware's Alpine package set at its verified build versions.
    # apk add can still install user packages, but apk upgrade cannot replace
    # the base packages with newer versions from Alpine repositories.
    configure_alpine(target, pinned_world(expected_packages))
    validate_target(target, expected_packages)
    return target, expected_packages, proot, qemu, env


def verify_sftp_runtime(proot, qemu, target, cache, env):
    server = '/' + SFTP_SERVER
    if server.encode() + b'\0' not in (target / 'usr/sbin/dropbear').read_bytes():
        raise ValueError('Dropbear SFTP subsystem path differs from the packaged helper')
    requests = subprocess.check_output(guest_command(proot, qemu, target, cache,
                                       [server, '-Q', 'requests']),
                                       env=env, text=True, timeout=30)
    if not {'open', 'close', 'read', 'write'} <= set(requests.splitlines()):
        raise ValueError('Packaged SFTP helper lacks required file-transfer operations')


def verify_media_runtime(proot, qemu, target, cache, env):
    for element in ('h264parse', 'jpegenc', 'v4l2codecs'):
        subprocess.run(guest_command(proot, qemu, target, cache,
                       ['/usr/bin/gst-inspect-1.0', element]),
                       env=dict(env, GST_PAGER='cat', GST_INSPECT_NO_COLORS='1'),
                       check=True, timeout=30, stdout=subprocess.DEVNULL)


def verify_runtime(args, lock, output, target, cache, proot, qemu, env):
    runtime = json.loads(subprocess.check_output(
        guest_command(proot, qemu, target, cache, ['/usr/bin/python3', '-B', '-c', PYTHON_PROBE]),
        env=env, text=True, timeout=60))
    check_python_runtime(runtime, lock)
    runtime_dependencies = None
    if args.wheelhouse is not None:
        import runtime_python

        def runtime_command(staging, argv):
            return guest_command(proot, qemu, target, cache, argv,
                                 extra_binds=((staging, '/python-install'),))

        runtime_dependencies = runtime_python.install(
            PYTHON_LOCK, args.wheelhouse.resolve(), output / 'python-install',
            runtime_command, env, digest)
    subprocess.run(guest_command(proot, qemu, target, cache, ['/usr/sbin/nginx', '-v']),
                   env=env, check=True, timeout=30)
    subprocess.run(guest_command(proot, qemu, target, cache, ['/usr/sbin/kexec', '--version']),
                   env=env, check=True, timeout=30)
    subprocess.run(guest_command(proot, qemu, target, cache, [
        '/bin/sh', '-ec', 'test -x /usr/bin/taskset; exec /usr/bin/taskset --version']),
        env=env, check=True, timeout=30)
    subprocess.run(guest_command(proot, qemu, target, cache, ['/sbin/mkfs.fat', '--help']),
                   env=env, check=True, timeout=30)
    usb_help = subprocess.check_output(guest_command(proot, qemu, target, cache, [
        '/bin/sh', '-ec', 'mount --help; blkid --help']), env=env, text=True, timeout=30)
    if '--no-canonicalize' not in usb_help or '--probe' not in usb_help:
        raise ValueError('Packaged USB mount/probe tools lack the required options')
    verify_media_runtime(proot, qemu, target, cache, env)
    ffmpeg = ['/usr/bin/ffmpeg', '-hide_banner']
    decoders = subprocess.check_output(guest_command(proot, qemu, target, cache, [*ffmpeg, '-decoders']),
                                       env=env, text=True, timeout=60)
    if not re.search(r'^\s*V\S*\s+h264\s', decoders, re.MULTILINE):
        raise ValueError('FFmpeg lacks the camera snapshot H.264 decoder')
    jpeg = subprocess.check_output(guest_command(proot, qemu, target, cache, [
        *ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=s=16x16',
        '-frames:v', '1', '-threads', '1', '-c:v', 'mjpeg', '-f', 'image2pipe', '-']),
        env=env, timeout=60)
    if not (jpeg.startswith(b'\xff\xd8') and jpeg.endswith(b'\xff\xd9')):
        raise ValueError('FFmpeg did not produce a JPEG snapshot')
    verify_sftp_runtime(proot, qemu, target, cache, env)
    return runtime, runtime_dependencies


def record_identity(record, mode, target):
    if record:
        import build_identity
        if build_identity.identity(ROOT, mode) != record:
            raise ValueError('Platform build identity changed during assembly')
        release = target / 'usr/lib/os-release'
        with release.open('a', encoding='utf-8') as stream:
            stream.write(f'K2_PLATFORM_VERSION="{record["platform_version"]}"\n')
            stream.write(f'BUILD_ID="{record["source_revision"]}"\n')
        (target / 'etc/k2-unlocked').mkdir(exist_ok=True)
        (target / 'etc/k2-unlocked/build.json').write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')


def verify_exported_runtime(archive, lock, output, cache, proot, qemu, env):
    with tempfile.TemporaryDirectory(prefix='runtime-check-', dir=output) as directory:
        target = Path(directory) / 'target'
        target.mkdir()
        extract_base(archive, target)
        verify_runtime(argparse.Namespace(wheelhouse=None), lock, output,
                       target, cache, proot, qemu, env)


def export_target(args, record, inputs, lock, output, target, runtime, runtime_dependencies, expected_packages):
    if source_inputs() != inputs:
        raise ValueError('Platform sources changed during the build')
    # Preserve headers in the build tree for the disposable wheel builder only.
    removed_headers = development_headers(target)
    removed_build_files = venv_build_files(target)
    removed_runtime_files = unwanted_runtime_files(target)
    manifest = dict(schema=1, profile='k2-alpine', build_profile='alpine',
                    distribution='alpine', distribution_version=lock['version'], arch=lock['arch'],
                    package_lock_sha256=digest(args.lock), installable=False, hardware_qualified=False,
                    inputs=inputs,
                    python=runtime, component_python=runtime_dependencies,
                    removed_development_headers=removed_headers,
                    removed_venv_build_files=removed_build_files,
                    removed_runtime_files=removed_runtime_files,
                    packages=expected_packages,
                    contains_credentials=False, contains_printer_identity=False,
                    scope='Pinned Alpine packages and Python environments.')
    manifest.update(record or {})
    if args.wheelhouse is not None:
        artifacts = artifact_root(args.artifacts_root) / 'alpine'
        with tempfile.TemporaryDirectory(prefix='alpine-export-', dir=output) as directory:
            archive = Path(directory) / 'rootfs.tar'
            export_tar(target, archive, omit=removed_headers + removed_build_files + removed_runtime_files)
            validate_runtime_archive(archive)
            verify_exported_runtime(archive, lock, output, args.cache.resolve(),
                                    args.proot.resolve(), args.qemu.resolve(),
                                    dict(os.environ, PROOT_NO_SECCOMP="1", OPENBLAS_NUM_THREADS="1"))
            publish_rootfs(archive, manifest, artifacts, release_version())
        print(f'Alpine rootfs: {artifacts}')
    else:
        print(f'APK-only target for the wheel builder: {target}')


def build(args):
    record = None
    mode = getattr(args, 'build_mode', None)
    if mode:
        import build_identity
        record = build_identity.identity(ROOT, mode)
    inputs = source_inputs()
    lock = read_lock(args.lock)
    output = args.output.resolve()
    if output.exists():
        raise ValueError('Use a new output directory; builds never merge target trees')
    cache = args.cache.resolve()
    cache.mkdir(parents=True, exist_ok=True)
    target, expected_packages, proot, qemu, env = bootstrap_target(args, lock, output, cache)
    install_runtime(target, MEDIA_LOCK, cache, args.fetch)
    runtime, runtime_dependencies = verify_runtime(args, lock, output, target, cache, proot, qemu, env)
    record_identity(record, mode, target)
    export_target(args, record, inputs, lock, output, target, runtime, runtime_dependencies, expected_packages)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-mode', choices=('candidate', 'release'),
                        help='Use the tracked Platform VERSION for image metadata')
    parser.add_argument('--lock', type=Path, default=LOCK)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--proot', type=Path, required=True)
    parser.add_argument('--qemu', type=Path, required=True)
    parser.add_argument('--artifacts-root', type=Path, help='Override the parent of the version directories')
    parser.add_argument('--wheelhouse', type=Path,
                        help='Install component dependency environments from a local ARM wheelhouse')
    parser.add_argument('--fetch', action='store_true', help='Download missing checksum-pinned inputs')
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, tarfile.TarError) as error:
        parser.exit(1, 'Alpine build failed: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
