#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Assemble a private developer-boot bundle from reviewed offline inputs."""
# SPDX-License-Identifier: GPL-2.0-only
import argparse
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess

import bootstrap as trial

ROOT = Path(__file__).resolve().parents[2]
SHARED_HELPERS = ('baseline.py', 'device_tree.py', 'pair_image.py', 'pair_storage.py', 'pair_transaction.py', 'stock_helpers.py')
DEVELOPER_HELPERS = ('workflow.py', 'pair_control.py', 'pair_recovery.py', 'pair_workflow.py')


def boot_tools():
    spec = importlib.util.spec_from_file_location(
        'boot_format', ROOT / 'compatibility-check/support/prepare-diagnostic.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def inspect_runlevels(debugfs):
    allowed = {
        'sysinit': {'devfs', 'dmesg', 'mdev', 'hwdrivers'},
        'boot': {'modules', 'sysctl', 'hostname', 'loopback', 'bootmisc', 'syslog', 'klogd', 'k2-boot-splash'},
        'default': {'k2-storage', 'k2-startup-checker', 'networking', 'k2-ssh', 'chronyd', 'k2-boot-splash-finish'},
        'shutdown': {'killprocs', 'mount-ro'},
    }
    seen = set()
    for row in debugfs('ls -p /etc/runlevels').splitlines():
        if not row.startswith('/'):
            continue
        level = row.split('/')[5]
        if level in ('.', '..'):
            continue
        seen.add(level)
        trial.require(level in allowed or level == 'nonetwork', 'Unexpected OpenRC runlevel: ' + level)
        names = {line.split('/')[5] for line in debugfs('ls -p /etc/runlevels/' + level).splitlines()
                 if line.startswith('/')} - {'.', '..'}
        if level == 'default' and 'k2-provision' in names and 'k2-startup-checker' not in names:
            names.remove('k2-provision')
            names.add('k2-startup-checker')
        # Current Linux base explicitly enables Alpine's local mount service.
        if level == 'boot':
            names.discard('localmount')
        expected = allowed.get(level, set())
        legacy = expected - {'k2-boot-splash', 'k2-boot-splash-finish'}
        trial.require(names in (expected, legacy, expected - {'k2-startup-checker'}, legacy - {'k2-startup-checker'}), 'Unexpected services in OpenRC runlevel: ' + level)
    trial.require(set(allowed) <= seen, 'Missing Platform OpenRC runlevels')


def inspect_rootfs(path, release, candidate):
    trial.require(path.is_file() and not path.is_symlink() and
                  path.stat().st_size == trial.storage.PAYLOADS['rootfs' + candidate][1],
                  'Use a complete 300 MiB offline ext4 image')
    with path.open('rb') as image:
        trial.ext4_image(image, path.stat().st_size)
    subprocess.run(['e2fsck', '-fn', str(path)], check=True, timeout=60, capture_output=True)

    def debugfs(command):
        result = subprocess.run(['debugfs', '-R', command, str(path)], check=True, text=True,
                                capture_output=True, timeout=20)
        errors = result.stderr.splitlines()[1:]  # debugfs version banner
        trial.require(not errors, 'Ext4 image failed inspection: ' + command)
        return result.stdout

    trial.require(debugfs('cat /etc/k2-unlocked/image-profile') == 'system\n',
                  'Expected the K2 Unlocked system profile')
    for name in ('/usr/libexec/k2-unlocked/storage-activate', '/sbin/init',
                 '/usr/libexec/k2-unlocked/wifi-activate', '/usr/sbin/dropbear', '/mnt/UDISK', '/lib/modules/' + release):
        trial.require('Inode:' in debugfs('stat ' + name), 'Missing input for developer boot: ' + name)
    inspect_runlevels(debugfs)
    for directory in ('usr/lib/k2-unlocked/klipper', 'usr/lib/k2-unlocked/moonraker',
                      'usr/lib/k2-unlocked/touchscreen', 'usr/lib/k2-unlocked/camera',
                      'usr/lib/k2-unlocked/creality-bridge', 'var/www/fluidd', 'var/www/mainsail'):
        names = {line.split('/')[5] for line in debugfs('ls -p /' + directory).splitlines()
                 if line.startswith('/')}
        trial.require(names == {'.', '..'}, 'Expected an empty application directory: ' + directory)
    init_scripts = {line.split('/')[5] for line in debugfs('ls -p /etc/init.d').splitlines() if line.startswith('/')}
    application_services = {'k2-klipper', 'k2-moonraker', 'k2-touchscreen', 'k2-camera', 'k2-creality-bridge'}
    trial.require(not init_scripts & application_services, 'Application service definitions found in the developer base')
    startup = ('::sysinit:/sbin/openrc sysinit\n::sysinit:/sbin/openrc boot\n'
               '::wait:/sbin/openrc default\n::shutdown:/sbin/openrc shutdown\n')
    trial.require(debugfs('cat /etc/inittab') == startup, 'Unexpected init commands in the developer image')


def developer_tree(data, args):
    fdt = ctypes.CDLL('libfdt.so.1')
    fdt.fdt_open_into.argtypes = (ctypes.c_char_p, ctypes.c_void_p, ctypes.c_int)
    fdt.fdt_path_offset.argtypes = (ctypes.c_void_p, ctypes.c_char_p)
    fdt.fdt_setprop.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int)
    fdt.fdt_pack.argtypes = (ctypes.c_void_p,)
    buffer = ctypes.create_string_buffer(len(data) + 4096)
    trial.require(fdt.fdt_open_into(data, buffer, len(buffer)) == 0, 'Invalid standard device tree')
    properties = trial.pair_image.baseline.tree_description(data)['properties']
    for node, name, _ in properties:
        if node.startswith('/soc/serial@') and node != '/soc/serial@2500000' and name == 'compatible':
            offset = fdt.fdt_path_offset(buffer, node.encode())
            trial.require(offset >= 0 and fdt.fdt_setprop(buffer, offset, b'status', b'disabled', 9) == 0,
                          'Could not disable a controller UART')
    chosen = fdt.fdt_path_offset(buffer, b'/chosen')
    args = args.encode()
    trial.require(chosen >= 0 and fdt.fdt_setprop(buffer, chosen, b'bootargs', args, len(args) + 1) == 0,
                  'Could not set the developer boot arguments')
    trial.require(fdt.fdt_pack(buffer) == 0, 'Could not pack developer device tree')
    return buffer.raw[:int.from_bytes(buffer.raw[4:8], 'big')]


def pack_kernel(folder):
    manifest = json.loads((folder / 'manifest.json').read_text())
    release = manifest.get('module_release')
    candidate = manifest.get('developer_slot')
    if candidate is None and manifest.get('developer_slot_b') is True:
        candidate = 'B'  # Previously built, B-bound developer kernels.
    trial.require(candidate in trial.ROOT_PARTITIONS, 'Expected a kernel built for a developer candidate slot')
    args = trial.command_line(candidate)
    trial.require(manifest.get('model') == 'k2-plus' and manifest.get('profile') == 'standard' and
                  manifest.get('initramfs_sha256') is None and
                  manifest.get('contains_printer_identity') is False and
                  isinstance(release, str) and release and all(c.isalnum() or c in '-_.' for c in release),
                  'Expected a Plus standard kernel built with --developer-slot')
    tools = boot_tools()
    for name in ('zImage', 'kernel.config', 'k2-plus.dtb'):
        trial.require(trial.sha256(folder / name) == manifest['files'][name], 'Kernel input digest differs: ' + name)
    image = (folder / 'zImage').read_bytes()
    config = (folder / 'kernel.config').read_bytes()
    trial.require(tools.embedded_config(image) == config and
                  b'CONFIG_EXT4_FS=y\n' in config and b'CONFIG_WATCHDOG_NOWAYOUT=y\n' not in config and
                  f'CONFIG_CMDLINE="{args}"\n'.encode() in config and b'CONFIG_CMDLINE_FORCE=y\n' in config,
                  'Kernel configuration is incompatible with the developer boot')
    original = (folder / 'k2-plus.dtb').read_bytes()
    data = developer_tree(original, args)
    boot = tools.boot_image(tools.append_linux_tree(image, data), tools.pad_bootloader_tree(data),
                            'k2-plus', command_line=args)
    trial.pair_image.validate(boot, command_line=args)
    return boot, release, candidate


def prepare(args):
    boot, release, candidate = pack_kernel(args.kernel)
    confirmed = trial.storage.pair(candidate)[0][-1]
    inspect_rootfs(args.rootfs, release, candidate)
    args.output.mkdir(mode=0o700)
    for name in trial.PROOFS:
        source = args.qualification / name
        trial.require(source.is_file() and not source.is_symlink(), 'Missing private qualification input: ' + name)
        shutil.copyfile(source, args.output / name)
        (args.output / name).chmod(0o600)
    shutil.copyfile(ROOT / 'platform/slot-trial/stock_wifi.py', args.output / 'stock_wifi.py')
    for name in SHARED_HELPERS:
        shutil.copyfile(ROOT / 'shared' / name, args.output / name)
    for name in DEVELOPER_HELPERS:
        shutil.copyfile(Path(__file__).with_name(name), args.output / name)
    for name in ('bootstrap.py', 'boot_spec.py'):
        shutil.copyfile(Path(__file__).with_name(name), args.output / name)
    (args.output / 'boot.img').write_bytes(boot)
    shutil.copyfile(args.rootfs, args.output / 'rootfs.ext4')
    files = {name: trial.sha256(args.output / name) for name in trial.PAYLOAD_FILES}
    for name in files:
        (args.output / name).chmod(0o600)
    review = args.output / 'developer-image.json'
    qualification = {name: trial.sha256(args.output / name) for name in trial.PROOFS}
    review.write_text(json.dumps(dict(schema=1, model='k2-plus', profile='developer-base', stock_slot=confirmed,
                                      files=files, qualification=qualification), indent=2, sort_keys=True) + '\n')
    print('Offline bundle review SHA-256: ' + trial.sha256(review))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel', 'rootfs', 'qualification', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    try:
        prepare(parser.parse_args())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, 'Developer bundle assembly failed: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
