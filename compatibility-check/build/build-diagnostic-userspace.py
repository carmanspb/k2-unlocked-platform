#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Build pinned static BusyBox for the diagnostic environment."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[2]
SHA256 = '3311dff32e746499f4df0d5df04d7eb396382d7e108bb9250e7b519b837043a4'
APPLETS = {'ash', 'cat', 'dmesg', 'echo', 'grep', 'head', 'httpd', 'ifconfig',
           'ln', 'mkdir', 'modprobe', 'mount', 'printf', 'route', 'sh', 'sleep', 'tee', 'test', 'tr',
           'udhcpc', 'uname', 'wc', 'timeout', 'reboot', 'setsid', 'rm', 'nslookup', 'wget'}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_wireless(args):
    bundle = getattr(args, 'wireless_bundle', None)
    wireless = None
    if bundle is not None:
        spec = importlib.util.spec_from_file_location('wireless', ROOT / 'compatibility-check/developer/wireless-diagnostic.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        wireless = module.load(bundle)
        os.umask(0o077)
    query = None
    query_folder = getattr(args, 'wireless_query', None)
    if query_folder is not None:
        if wireless is None:
            raise ValueError('Capability queries require the explicit private wireless bundle')
        spec = importlib.util.spec_from_file_location('query', ROOT / 'compatibility-check/developer/build-iw.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        query = module.load(query_folder)
    return wireless, query


def prepare_workspace(args, output, wireless):
    marker = output / '.k2-diagnostic-userspace'
    if output.exists() and any(output.iterdir()):
        if not args.reuse or not marker.is_file() or marker.read_text().strip() != SHA256:
            raise ValueError('Use a fresh output directory or this build cache with --reuse')
    else:
        output.mkdir(parents=True, exist_ok=True)
        with tarfile.open(args.archive, 'r:bz2') as archive:
            archive.extractall(output, filter='data')
        marker.write_text(SHA256 + '\n')
    if wireless is not None:
        output.chmod(0o700)


def compile_busybox(args, output):
    source = output / 'busybox-1.37.0'
    obj = output / 'build'
    obj.mkdir(exist_ok=True)
    env = os.environ.copy()
    env.update(SOURCE_DATE_EPOCH='0', KCONFIG_NOTIMESTAMP='1',
               KBUILD_BUILD_TIMESTAMP='1970-01-01 00:00:00 UTC', LC_ALL='C')
    make = ['make', '-C', str(source), f'O={obj}', 'ARCH=arm',
            'CROSS_COMPILE=arm-linux-gnueabihf-',
            f'EXTRA_CFLAGS=-ffile-prefix-map={source}=. -fmacro-prefix-map={source}=.']
    subprocess.run(make + ['allnoconfig'], env=env, check=True)
    # Merge into a complete all-no configuration, then resolve dependencies.
    updates = {line.split('=', 1)[0]: line for line in
               (ROOT / 'compatibility-check/runtime/diagnostic/busybox.config').read_text().splitlines() if '=' in line}
    lines = (obj / '.config').read_text().splitlines()
    for index, line in enumerate(lines):
        match = re.match(r'(?:# )?(CONFIG_[A-Z0-9_]+)(?:=| is)', line)
        if match and match[1] in updates:
            lines[index] = updates.pop(match[1])
    (obj / '.config').write_text('\n'.join(lines + list(updates.values())) + '\n')
    subprocess.run(make + ['oldconfig'], env=env, input='\n' * 2000, text=True, check=True)
    subprocess.run(make + [f'-j{args.jobs}'], env=env, check=True)
    table = (obj / 'include/applet_tables.h').read_text()
    applets = set(re.findall(r'^"([a-z0-9_-]+)" "\\0"$', table, re.M))
    if applets != APPLETS:
        raise ValueError(f'Unexpected BusyBox applets: {sorted(applets ^ APPLETS)}')
    check_config((obj / '.config').read_text())
    destination = output / 'artifacts'
    destination.mkdir(exist_ok=True)
    for name, path in [('busybox', obj / 'busybox'), ('busybox.config', obj / '.config')]:
        (destination / name).write_bytes(path.read_bytes())
    return destination, env, applets


def compile_helpers(args, destination, env, wireless, query):
    spec = importlib.util.spec_from_file_location('prepare', ROOT / 'compatibility-check/support/prepare-diagnostic.py')
    prepare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prepare)
    subprocess.run(['arm-linux-gnueabihf-gcc', '-static', '-Os', '-std=c11',
                    '-Wall', '-Wextra', '-Werror', '-Wno-format-truncation',
                    f'-ffile-prefix-map={ROOT}=.', '-o', str(destination / 'k2-persist'),
                    str(ROOT / 'compatibility-check/runtime/diagnostic/persist.c')], env=env, check=True)
    subprocess.run(['arm-linux-gnueabihf-gcc', '-static', '-O2', '-std=c11',
                    '-Wall', '-Wextra', '-Werror', f'-ffile-prefix-map={ROOT}=.',
                    '-o', str(destination / 'k2-slotlog'),
                    str(ROOT / 'compatibility-check/runtime/diagnostic/slotlog.c')], env=env, check=True)
    prepare.check_slot_logger((destination / 'k2-slotlog').read_bytes())
    operator = None
    if getattr(args, 'operator_runtime', None):
        if not getattr(args, 'peripheral_drivers', False) or wireless is None or query is None:
            raise ValueError('Operator checks require peripherals and explicit private wireless/query inputs')
        operator = prepare.operator_tools().load(args.operator_runtime)
        subprocess.run(['arm-linux-gnueabihf-gcc', '-static', '-Os', '-std=c11', '-Wall', '-Wextra', '-Werror',
                        '-ffile-prefix-map=' + str(ROOT) + '=.', '-o', str(destination / 'k2-network-input'),
                        str(ROOT / 'compatibility-check/runtime/diagnostic/network-input.c')], env=env, check=True)
        operator['input_binary'] = (destination / 'k2-network-input').read_bytes()
    peripherals = None
    if getattr(args, 'peripheral_drivers', False):
        subprocess.run(['arm-linux-gnueabihf-gcc', '-static', '-O2', '-std=c11',
                        '-Wall', '-Wextra', '-Werror', f'-ffile-prefix-map={ROOT}=.',
                        '-o', str(destination / 'k2-peripherals'),
                        str(ROOT / 'compatibility-check/runtime/diagnostic/peripherals.c')], env=env, check=True)
        peripherals = (destination / 'k2-peripherals').read_bytes()
        prepare.check_static_arm(peripherals)
    watchdog = None
    if getattr(args, 'watchdog_expiry_probe', False):
        if peripherals is None or operator is not None:
            raise ValueError('Watchdog expiry requires a no-USB peripheral build')
        subprocess.run(['arm-linux-gnueabihf-gcc','-static','-Os','-std=c11','-Wall','-Wextra','-Werror',
                        f'-ffile-prefix-map={ROOT}=.','-o',str(destination/'k2-watchdog-expiry'),
                        str(ROOT/'compatibility-check/runtime/diagnostic/watchdog-expiry.c')],env=env,check=True)
        watchdog = (destination/'k2-watchdog-expiry').read_bytes()
        prepare.check_static_arm(watchdog)
    return prepare, peripherals, operator, watchdog


def pack_userspace(destination, prepare, applets, wireless, query, peripherals, operator, watchdog):
    archive, compressed = prepare.ramdisk((destination / 'busybox').read_bytes(),
                                         (destination / 'k2-persist').read_bytes(),
                                         (destination / 'k2-slotlog').read_bytes(), wireless, query, peripherals, operator, watchdog)
    (destination / 'initramfs.cpio').write_bytes(archive)
    (destination / 'initramfs.cpio.gz').write_bytes(compressed)
    manifest = {'schema': 1, 'source_sha256': SHA256, 'applets': sorted(applets),
                'contains_printer_identity': wireless is not None,
                'diagnostic_peripherals': peripherals is not None,
                'operator_runtime_sha256': operator['manifest_sha256'] if operator else None,
                'watchdog_expiry_source_sha256': digest(ROOT/'compatibility-check/runtime/diagnostic/watchdog-expiry.c') if watchdog else None,
                'peripheral_source_sha256': digest(ROOT / 'compatibility-check/runtime/diagnostic/peripherals.c') if peripherals else None,
                'wireless_bundle_sha256': wireless['manifest_sha256'] if wireless else None,
                'wireless_tool_sha256': digest(ROOT / 'compatibility-check/developer/wireless-diagnostic.py') if wireless else None,
                'wireless_query_manifest_sha256': query['manifest_sha256'] if query else None,
                'files': {name: digest(destination / name) for name in
                          (('busybox', 'busybox.config', 'k2-persist', 'k2-slotlog', 'initramfs.cpio', 'initramfs.cpio.gz') + (('k2-peripherals',) if peripherals else ()) + (('k2-network-input',) if operator else ()) + (('k2-watchdog-expiry',) if watchdog else ()))},
                'input_config_sha256': digest(ROOT / 'compatibility-check/runtime/diagnostic/busybox.config'),
                'logger_source_sha256': digest(ROOT / 'compatibility-check/runtime/diagnostic/persist.c'),
                'slot_logger_source_sha256': digest(ROOT / 'compatibility-check/runtime/diagnostic/slotlog.c'),
                'init_sha256': digest(ROOT / 'compatibility-check/runtime/diagnostic/init'),
                'wireless_regulatory_sha256': digest(ROOT / 'compatibility-check/runtime/diagnostic/wireless-regulatory') if query else None,
                'dhcp_sha256': digest(ROOT / 'compatibility-check/runtime/diagnostic/dhcp'),
                'usb_sha256': digest(ROOT / 'compatibility-check/runtime/diagnostic/usb')}
    (destination / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')


def build(args):
    if digest(args.archive) != SHA256:
        raise ValueError('BusyBox source checksum mismatch')
    output = args.output.resolve()
    wireless, query = load_wireless(args)
    prepare_workspace(args, output, wireless)
    destination, env, applets = compile_busybox(args, output)
    prepare, peripherals, operator, watchdog = compile_helpers(args, destination, env, wireless, query)
    pack_userspace(destination, prepare, applets, wireless, query, peripherals, operator, watchdog)


def check_config(text):
    settings = set(text.splitlines())
    for required in ('CONFIG_STATIC=y', 'CONFIG_HEAD=y', 'CONFIG_FEATURE_FANCY_HEAD=y', 'CONFIG_TIMEOUT=y',
                     'CONFIG_FEATURE_SH_MATH=y', 'CONFIG_FEATURE_SH_MATH_BASE=y',
                     'CONFIG_MODPROBE=y', 'CONFIG_DEFAULT_MODULES_DIR="/lib/modules"',
                     'CONFIG_DEFAULT_DEPMOD_FILE="modules.dep"'):
        if required not in settings:
            raise ValueError('Diagnostic BusyBox requires ' + required)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--reuse', action='store_true')
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--peripheral-drivers', action='store_true', help='Include isolated display/input/UVC checks')
    parser.add_argument('--watchdog-expiry-probe', action='store_true', help='Include the explicit watchdog-expiry diagnostic')
    parser.add_argument('--operator-runtime', type=Path, help='Development-only USB-fed Wi-Fi and physical touch checks')
    parser.add_argument('--wireless-bundle', type=Path,
                        help='Private same-printer firmware initialization bundle')
    parser.add_argument('--wireless-query', type=Path,
                        help='Pinned static iw artifacts for fixed read-only capability and regulatory queries')
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error('Jobs must be positive')
    try:
        build(args)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Userspace build failed: {error}\n')
