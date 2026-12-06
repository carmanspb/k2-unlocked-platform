#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Verify diagnostic log survival after an abrupt VM stop, using disposable disks."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time


def run(command, **kwargs):
    return subprocess.run(command, check=True, capture_output=True, **kwargs)


def prepare_disk(args, out):
    filesystem = out / 'udisk.ext4'
    with filesystem.open('wb') as f:
        f.truncate(256 * 1024 * 1024)
    staging = out / 'staging'
    staging.mkdir()
    if args.case == 'symlink':
        (staging / 'k2-unlocked-diagnostics').symlink_to('/should-not-be-used')
    if args.case == 'full':
        base = staging / 'k2-unlocked-diagnostics'
        base.mkdir(mode=0o700)
        for number in range(1, 17):
            (base / f'boot-{number:02d}').mkdir(mode=0o700)
    # mkfs -d retains host ownership; debugfs sets fixture directories to guest root.
    run(['mkfs.ext4', '-q', '-F', '-L', 'UDISK', '-d', str(staging), str(filesystem)])
    if args.case == 'full':
        for name in [''] + [f'/boot-{number:02d}' for number in range(1, 17)]:
            run(['debugfs', '-w', '-R', f'set_inode_field /k2-unlocked-diagnostics{name} uid 0', str(filesystem)])
    if args.case == 'dirty':
        run(['debugfs', '-w', '-R', 'set_super_value state 0', str(filesystem)])
    disk = out / 'disposable.img'
    with disk.open('wb') as f:
        f.truncate(272 * 1024 * 1024)
    # Entirely new file owned by this test. Never accepts a host disk argument.
    run(['sfdisk', str(disk)], input=('label: gpt\nstart=2048,size=8192,name=bootA\nstart=10240,size=524288,name=' + ('OTHER' if args.case == 'wrong-label' else 'UDISK') + '\n').encode())
    offset = 10240 * 512
    protected = b'protected-stock-kernel-fixture\n' * 1024
    with disk.open('r+b') as f, filesystem.open('rb') as source:
        f.seek(2048 * 512)
        f.write(protected)
        f.seek(offset)
        while block := source.read(1024 * 1024):
            f.write(block)
    original = hashlib.sha256(disk.read_bytes()[:offset]).hexdigest()
    return filesystem, disk, offset, original


def await_startup(vm, log, args):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if vm.poll() is not None:
            raise RuntimeError('VM exited before logging; inspect console.log')
        text = log.read_text(errors='replace')
        if 'diagnostic-startup-complete' in text:
            expected = ('persistent-logging-started' if args.case == 'clean'
                        else 'persistent-logging-unavailable')
            if expected not in text:
                raise RuntimeError('Unexpected persistence outcome; inspect console.log')
            time.sleep(2)
            break
        time.sleep(0.25)
    else:
        raise RuntimeError('VM startup timeout')


def run_guest(args, out, kernel, disk):
    command = [args.qemu, '-M', 'virt', '-cpu', 'cortex-a7', '-smp', '2', '-m', '512',
               '-nodefaults', '-display', 'none', '-monitor', 'none', '-serial', 'stdio',
               '-no-reboot', '-kernel', str(kernel), '-append', 'console=ttyAMA0 rdinit=/init panic=0',
               '-drive', f'file={disk},format=raw,if=none,id=logs,cache=directsync',
               '-device', 'virtio-blk-device,drive=logs']
    log = out / 'console.log'
    with log.open('wb') as stream:
        vm = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream)
        try:
            await_startup(vm, log, args)
        finally:
            # No orderly unmount: model a sudden loss of power.
            vm.kill()
            vm.wait(timeout=10)


def recover_logs(out, disk, filesystem, offset):
    with disk.open('rb') as source, filesystem.open('wb') as target:
        source.seek(offset)
        remaining = 256 * 1024 * 1024
        while remaining:
            block = source.read(min(1024 * 1024, remaining))
            if not block:
                raise ValueError('Truncated disposable disk')
            target.write(block)
            remaining -= len(block)
    # Journal replay is on the disposable host file only, never on printer storage.
    result = subprocess.run(['e2fsck', '-fy', str(filesystem)], capture_output=True)
    if result.returncode not in (0, 1):
        raise RuntimeError('Disposable filesystem recovery failed')
    recovered = out / 'recovered'
    recovered.mkdir()
    run(['debugfs', '-R', f'rdump /k2-unlocked-diagnostics {recovered}', str(filesystem)])
    folder = recovered / 'k2-unlocked-diagnostics/boot-01'
    progress = (folder / 'progress.log').read_text()
    messages = (folder / 'kernel.log').read_text()
    startup = (folder / 'startup.log').read_text()
    for marker in ('diagnostic-init-entered', 'device-filesystem-mounted', 'storage-probe-begin',
                   'storage-partition-found', 'storage-inspection-mounted-read-only',
                   'storage-run-created', 'diagnostic-startup-complete'):
        if marker not in startup:
            raise ValueError(f'Missing private startup milestone: {marker}')
    if startup.count('diagnostic-init-entered') != 1:
        raise ValueError('Startup snapshots duplicated the earlier log prefix')
    for milestone in ('diagnostic-init-started', 'persistent-logging-started', 'basic-inventory-complete',
                      'diagnostic-startup-complete', 'kernel-reader-ready'):
        if milestone not in progress:
            raise ValueError(f'Missing durable milestone: {milestone}')
    if 'Linux version 6.' not in messages or 'Run /init as init process' not in messages:
        raise ValueError('Early kernel messages were not retained')
    if 'wired-interface-unavailable' not in progress:
        raise ValueError('Test must finish without a network interface')
    if 'vda1 1' not in progress:
        raise ValueError('Non-log partition was not marked read-only')
    if 'vda1' not in messages:
        raise ValueError('Protected partition missing from fixture')
    print(json.dumps({'no_guest_network': True, 'abrupt_vm_stop': True,
                      'early_kernel_logs_recovered': True, 'progress_recovered': True,
                      'protected_partition_unchanged': True, 'hardware_tested': False}))


def test(args):
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    image = args.image.resolve()
    manifest = json.loads((image / 'manifest.json').read_text())
    kernel = image / 'zImage'
    if hashlib.sha256(kernel.read_bytes()).hexdigest() != manifest['files']['zImage']:
        raise ValueError('Kernel checksum mismatch')
    filesystem, disk, offset, original = prepare_disk(args, out)
    run_guest(args, out, kernel, disk)
    if hashlib.sha256(disk.read_bytes()[:offset]).hexdigest() != original:
        raise ValueError('Protected partition or GPT changed')
    if args.case != 'clean':
        if args.case in ('wrong-label', 'dirty', 'symlink'):
            # Refusal must not write the filesystem, including its journal.
            with disk.open('rb') as source:
                source.seek(offset)
                if source.read(256 * 1024 * 1024) != filesystem.read_bytes():
                    raise ValueError('Refused filesystem was modified')
        print(json.dumps({'case': args.case, 'persistence_refused': True,
                          'ram_startup_completed': True, 'protected_partition_unchanged': True}))
        return
    recover_logs(out, disk, filesystem, offset)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='Fresh disposable VM directory')
    parser.add_argument('--qemu', default='qemu-system-arm')
    parser.add_argument('--case', choices=('clean', 'wrong-label', 'symlink', 'dirty', 'full'), default='clean')
    args = parser.parse_args()
    try:
        test(args)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Persistent smoke test failed: {error}\n')
