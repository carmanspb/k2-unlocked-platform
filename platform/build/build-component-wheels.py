#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Build component dependency wheels offline in a disposable Alpine ARM tree."""
# SPDX-License-Identifier: GPL-2.0-only
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import shlex
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent / 'support'), str(ROOT / 'shared')]
from build_cache import cached
from runtime_python import choose_wheel

PROFILE = ROOT / 'platform/rootfs/profiles/system'
INPUTS = PROFILE / 'python-inputs.lock.json'
TOOLCHAIN = PROFILE / 'python-build-apks.lock.json'
CROSS_SOURCES = {'cffi', 'streaming-form-data'}
PIP_OPTIONS = ['--isolated', '--disable-pip-version-check', '--no-cache-dir', 'wheel',
               '--no-index', '--no-deps', '--no-build-isolation']


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def copy_verified(root, name, expected, destination):
    source = root / name
    if Path(name).name != name or not source.is_file() or source.is_symlink() or digest(source) != expected:
        raise ValueError('Missing or modified build input: ' + name)
    shutil.copyfile(source, destination / name)


def cross_environment(cc, target, output, env):
    machine = subprocess.check_output([cc, '-dumpmachine'], text=True, timeout=10).strip()
    if not machine.startswith('arm') or not machine.endswith('musleabihf'):
        raise ValueError('Python cross-builds require an ARM hard-float musl compiler')
    support = output / 'cross-environment'
    support.mkdir()
    (support / 'sitecustomize.py').write_text(
        "import sysconfig\n"
        "sysconfig.get_config_vars().update(EXT_SUFFIX='.cpython-314-arm-linux-musleabihf.so',"
        " SOABI='cpython-314-arm-linux-musleabihf', MULTIARCH='arm-linux-musleabihf')\n")
    wrapper = support / 'cc'
    wrapper.write_text(
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        "cc = os.environ['K2_CROSS_CC']\n"
        "args = [arg for arg in sys.argv[1:] if arg != '-L/usr/lib' and "
        "not arg.startswith(('-I/usr/include/', '-L/usr/lib/'))]\n"
        "os.execv(cc, [cc, *args])\n")
    wrapper.chmod(0o755)
    include = target / 'usr/include'
    library = target / 'usr/lib'
    return dict(env, CC=str(wrapper), K2_CROSS_CC=str(cc), PYTHONPATH=str(support),
                _PYTHON_HOST_PLATFORM='linux-armv7l',
                CFLAGS=f'-I{shlex.quote(str(include / "python3.14"))} -I{shlex.quote(str(include))} -g0 -ffile-prefix-map=/tmp=.',
                LDFLAGS=f'-L{shlex.quote(str(library))}', PKG_CONFIG_SYSROOT_DIR=str(target),
                PKG_CONFIG_LIBDIR=str(library / 'pkgconfig'))


def stage_inputs(args, base, packages, entries):
    output = args.output.resolve()
    output.mkdir()
    guest_root = output / 'builder'
    shutil.copytree(base, guest_root, symlinks=True)
    build_inputs = output / 'inputs'
    build_inputs.mkdir()
    wheels = output / 'wheels'
    wheels.mkdir()
    for item in packages:
        copy_verified(args.apk_cache, item['file'], item['sha256'], build_inputs)
    for name, item in sorted(entries.items()):
        destination = wheels if item['type'] == 'bdist_wheel' else build_inputs
        copy_verified(args.python_cache, name, item['sha256'], destination)
    return output, guest_root, build_inputs, wheels


def build_source_wheels(args, entries, guest, env, guest_root, output, wheels, build_inputs):
    cross_cc = args.cross_cc.absolute() if args.cross_cc is not None else None
    cross_env = None
    if cross_cc is not None:
        subprocess.run([args.host_python, '-B', '-c',
                        'import sys, setuptools; assert sys.version_info[:2] == (3, 14); '
                        'assert setuptools.__version__ == "78.1.1"'],
                       check=True, timeout=10)
        cross_env = cross_environment(cross_cc, guest_root, output, env)
    cross_sources = []
    for name, item in sorted(entries.items()):
        if item['type'] != 'sdist':
            continue
        if cross_env is not None and item['name'] in CROSS_SOURCES:
            subprocess.run([args.host_python, '-B', '-m', 'pip', *PIP_OPTIONS,
                            '--wheel-dir', str(wheels), str(build_inputs / name)],
                           env=cross_env, check=True, timeout=600)
            cross_sources.append(name)
            continue
        build_options = ['SKIP_CYTHON=1'] if item['name'] == 'dbus-fast' else []
        subprocess.run([*guest, '/usr/bin/env', *build_options, 'PATH=/usr/bin:/bin:/usr/sbin:/sbin',
                        'CC=/usr/bin/gcc', 'CXX=/usr/bin/g++', 'AR=/usr/bin/ar',
                        'CFLAGS=-g0 -ffile-prefix-map=/tmp=.', 'CXXFLAGS=-g0 -ffile-prefix-map=/tmp=.',
                        '/usr/bin/python3', '-I', '-B', '-m', 'pip', *PIP_OPTIONS,
                        '--wheel-dir', '/built-wheels',
                        '/build-inputs/' + name],
                       env=env, check=True, timeout=1200)
    return cross_cc, cross_sources


def wheel_guest(args, guest_root, build_inputs, wheels, *, installing=False):
    if args.bwrap:
        # binfmt_misc handles nested compiler processes without a ptrace supervisor.
        # Without procfs, apk uses file-backed package hooks. QEMU cannot execute
        # the BusyBox trigger through apk's sealed /proc/self/fd script here.
        proc = [] if installing else ['--proc', '/proc']
        return [str(args.bwrap.resolve()), '--die-with-parent', '--unshare-all',
                '--uid', '0', '--gid', '0', '--bind', str(guest_root), '/',
                '--dev', '/dev', *proc, '--chdir', '/',
                '--ro-bind', str(build_inputs), '/build-inputs',
                '--bind', str(wheels), '/built-wheels', '--clearenv',
                '--setenv', 'PATH', '/usr/bin:/bin:/usr/sbin:/sbin',
                '--setenv', 'HOME', '/root', '--setenv', 'LC_ALL', 'C',
                '--setenv', 'TZ', 'UTC', '--setenv', 'PYTHONHASHSEED', '0',
                '--setenv', 'SOURCE_DATE_EPOCH', '315532800',
                '--setenv', 'OPENBLAS_NUM_THREADS', '1', '--']
    return [str(args.proot.resolve()), '-0', '-r', str(guest_root), '-q', str(args.qemu.resolve()),
             '-b', '/dev/null', '-b', '/dev/urandom', '-b', str(build_inputs) + ':/build-inputs',
             '-b', str(wheels) + ':/built-wheels', '-w', '/']


def build(args):
    base = args.base_target.resolve()
    if (not (base / 'lib/apk/db/installed').is_file() or
            (base / 'etc/k2-unlocked/image-profile').exists() or
            (base / 'usr/lib/k2-unlocked/venvs').exists()):
        raise ValueError('Use the fresh APK-only Alpine build target before installing Python environments')
    packages = json.loads(TOOLCHAIN.read_text())
    lock = json.loads(INPUTS.read_text())
    entries = {item['filename']: item for environment in lock['environments'].values()
               for item in environment['inputs']}
    entries[lock['installer']['filename']] = lock['installer']
    if args.fetch:
        for cache, items in ((args.apk_cache, packages), (args.python_cache, entries.values())):
            cache.mkdir(parents=True, exist_ok=True)
            for item in items:
                cached({**item, 'file': item.get('file') or item['filename']}, cache, True)
    output, guest_root, build_inputs, wheels = stage_inputs(args, base, packages, entries)
    guest = wheel_guest(args, guest_root, build_inputs, wheels)
    env = dict(os.environ, PROOT_NO_SECCOMP='1', LC_ALL='C', TZ='UTC',
               PYTHONHASHSEED='0', SOURCE_DATE_EPOCH='315532800', OPENBLAS_NUM_THREADS='1')
    installer = wheel_guest(args, guest_root, build_inputs, wheels, installing=True)
    subprocess.run([*installer, '/sbin/apk', '--no-network', '--no-cache', '--repositories-file', '/dev/null',
                    'add', '--force-non-repository', *('/build-inputs/' + item['file'] for item in packages)],
                   env=env, check=True, timeout=900)
    cross_cc, cross_sources = build_source_wheels(
        args, entries, guest, env, guest_root, output, wheels, build_inputs)
    result = {name: choose_wheel(item, wheels, digest).name for name, item in sorted(entries.items())}
    manifest = {'schema': 1, 'inputs_sha256': digest(INPUTS), 'build_apks_sha256': digest(TOOLCHAIN),
                'builder_sha256': digest(Path(__file__).resolve()),
                'wheels': {filename: {'source': name, 'sha256': digest(wheels / filename)}
                           for name, filename in result.items()}}
    if cross_sources:
        manifest['cross_compiler'] = {
            'driver_sha256': digest(cross_cc), 'sources': cross_sources,
            'version': subprocess.check_output([cross_cc, '-dumpfullversion'], text=True, timeout=10).strip(),
        }
    (wheels / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('base-target', 'apk-cache', 'python-cache', 'output', 'proot', 'qemu'):
        parser.add_argument('--' + option, type=Path, required=True)
    parser.add_argument('--bwrap', type=Path, help='Use Bubblewrap and registered ARM binfmt for wheel builds')
    parser.add_argument('--fetch', action='store_true', help='Download missing checksum-pinned wheel inputs')
    parser.add_argument('--cross-cc', type=Path, help='Optional ARM Linux musl compiler for CFFI and streaming-form-data')
    parser.add_argument('--host-python', default='python3', help='Python 3.14 with pip and setuptools for cross builds')
    try:
        build(parser.parse_args())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, 'Python wheel build failed: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
