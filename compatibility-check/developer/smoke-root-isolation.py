#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Reject wrong-root/init boots on disposable ARM VM disks; no printer access."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, (ROOT / filename))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


vm = module('isolation_vm', 'compatibility-check/developer/smoke-minimal-rootfs.py')
common = vm.common


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as source:
        for data in iter(lambda: source.read(1024 * 1024), b''):
            result.update(data)
    return result.hexdigest()


def prepare_rootfs(args, scratch, archive, output):
    tree = scratch / 'root'
    tree.mkdir()
    with tarfile.open(archive) as source:
        source.extractall(tree, filter=common.root_filter)
    init = tree / 'sbin/init'
    if not init.parent.resolve().is_relative_to(tree.resolve()):
        raise ValueError('Init parent escapes VM scratch root')
    init.unlink()
    init = common.safe_target(tree, 'sbin/init')
    init.write_text('#!/bin/sh\necho stock-init-must-not-run >/dev/console\nwhile :; do sleep 1; done\n')
    init.chmod(0o755)
    if args.case == 'missing-init':
        common.safe_target(tree, 'usr/sbin/k2-minimal-init').unlink()
    pseudo = scratch / 'pseudo.txt'
    pseudo.write_text('dev/console c 0600 0 0 5 1\n')
    image = scratch / 'rootfs.squashfs'
    with (output / 'image-build.log').open('wb') as log:
        subprocess.run(['mksquashfs', str(tree), str(image), '-noappend', '-all-root', '-comp', 'gzip',
                        '-no-xattrs', '-no-progress', '-mkfs-time', '0', '-all-time', '0', '-processors', '2',
                        '-pf', str(pseudo)], check=True, stdout=log, stderr=log)
    return image


def boot_negative_fixture(command, env, console, expected):
    with console.open('wb') as log:
        process = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 45
            while process.poll() is None and time.monotonic() < deadline:
                if expected.encode() in console.read_bytes():
                    break
                time.sleep(.1)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill(); process.wait(timeout=5)


def verify_negative_result(args, console, expected, disk, before, km, output):
    text = console.read_text(errors='replace')
    checks = {'expected_rejection': expected in text and 'Kernel panic' in text,
              'stock_init_never_ran': 'stock-init-must-not-run' not in text,
              'unique_init_never_ran': 'minimal-linux-unique-init-entered' not in text,
              'disposable_disk_unchanged': digest(disk) == before}
    if args.case != 'missing-init':
        checks['root_never_mounted'] = 'VFS: Mounted root' not in text
    else:
        checks['only_read_only_root_mounted'] = 'VFS: Mounted root (squashfs filesystem) readonly' in text
    result = {'schema': 1, 'case': args.case, 'status': 'passed' if all(checks.values()) else 'failed',
              'checks': checks, 'kernel_sha256': km['files']['zImage'], 'vm_only': True,
              'scope': 'Fail-closed root/init behavior on disposable virtio partitions. No physical boot, reset or recovery qualification.'}
    (output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    return 0 if result['status'] == 'passed' else 1


def run(args):
    km = json.loads((args.kernel / 'manifest.json').read_text())
    rm = json.loads((args.rootfs / 'manifest.json').read_text())
    if (km.get('profile') != 'minimal-ssh' or rm.get('profile') != 'k2-minimal-trial' or
            km.get('contains_printer_identity') is not False or rm.get('contains_printer_identity') is not False or
            rm.get('kernel_sha256') != km['files']['zImage']):
        raise ValueError('Use matching generic minimal kernel and assembled rootfs')
    zimage = common.checked(args.kernel, km, 'zImage')
    common.checked(args.kernel, km, 'k2-plus.dtb')
    archive = common.checked(args.rootfs, rm, 'rootfs.tar', nested=True)
    output = args.output.resolve()
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='reject-', dir=output) as temporary:
        scratch = Path(temporary)
        image = prepare_rootfs(args, scratch, archive, output)
        disk, _, _, _, _ = vm.paired_disk(scratch, image, args.kernel, zimage, 'valid')
        root = '/dev/vda7'
        init_command = '/usr/sbin/k2-minimal-init'
        fstype = 'squashfs'
        if args.case == 'active-root':
            if image.stat().st_size > 8192 * 512:
                raise ValueError('Negative rootfsA fixture exceeds its disposable partition')
            with disk.open('r+b') as target, image.open('rb') as source:
                target.seek(73728 * 512)
                for data in iter(lambda: source.read(128 * 1024), b''):
                    target.write(data)
            root = '/dev/vda6'
        elif args.case == 'wrong-init':
            init_command = '/sbin/init'
        elif args.case == 'wrong-fstype':
            fstype = 'ext4'
        before = digest(disk)
        command = [str(args.qemu.resolve()), '-M', 'virt', '-cpu', 'cortex-a7', '-m', '512M',
                   '-kernel', str(zimage.resolve()), '-append',
                   'console=ttyAMA0 earlycon=pl011,0x09000000 root=' + root + ' rootfstype=' + fstype + ' ro init=' + init_command + ' panic=0',
                   '-drive', 'if=none,id=root,format=raw,file=' + str(disk),
                   '-device', 'virtio-blk-device,drive=root', '-nic', 'none', '-nographic', '-no-reboot']
        env = os.environ.copy()
        if args.qemu_library_path:
            env['LD_LIBRARY_PATH'] = str(args.qemu_library_path.resolve())
        console = output / 'console.log'
        expected = {'active-root': 'K2 minimal root policy rejected mount',
                    'wrong-init': 'K2 minimal init policy rejected boot arguments',
                    'wrong-fstype': 'K2 minimal root policy rejected mount',
                    'missing-init': 'Requested init /usr/sbin/k2-minimal-init failed'}[args.case]
        boot_negative_fixture(command, env, console, expected)
        return verify_negative_result(args, console, expected, disk, before, km, output)


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel', 'rootfs', 'qemu', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--case', choices=('active-root', 'wrong-init', 'missing-init', 'wrong-fstype'), required=True)
    parser.add_argument('--qemu-library-path', type=Path)
    raise SystemExit(run(parser.parse_args()))
