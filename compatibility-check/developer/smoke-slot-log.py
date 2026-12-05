#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise B-tail writes on a newly created disposable ARM VM disk only."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import stat
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def prepare_disk(args, out, slotlog):
    original = (args.image / 'boot.img').read_bytes()
    image = original if args.case == 'unarmed' else slotlog.arm(original)
    if args.case == 'bad-prefix':
        image = bytearray(image)
        image[4096] ^= 1
    if args.case == 'dirty-window':
        image = bytearray(image)
        image[-1] = 1
    disk = out / 'disposable.img'
    with disk.open('xb') as target:
        target.truncate(32 * 1024 * 1024)
    label = 'OTHER' if args.case == 'wrong-label' else 'bootB'
    partition_table = ('label: gpt\n'
                       'start=2048,size=2048,name=prefix\n'
                       'start=4096,size=2048,name=env\n'
                       'start=6144,size=2048,name=env-redund\n'
                       'start=8192,size=8192,name=bootA\n'
                       f'start=16384,size=32768,name={label}\n')
    subprocess.run(['sfdisk', str(disk)], input=partition_table.encode(), check=True, capture_output=True)
    b_start = 16384 * 512
    with disk.open('r+b') as target:
        target.seek(8192 * 512)
        target.write(b'protected-stock-A-fixture\n' * 1024)
        target.seek(b_start)
        target.write(image)
    before = disk.read_bytes()
    return disk, b_start, before


def prepare_guest_archive(args, out, prepare, slotlog, binary):
    payload = b'diagnostic-init-entered\nkernel-release-slotlog-fixture\n' + bytes(range(256)) * 256
    if args.case == 'oversized':
        payload = b'x' * (slotlog.CAPACITY + 1)
    if args.case == 'power-cut':
        payload = bytes(65536)
    init = b'''#!/bin/sh
export PATH=/bin
set -eu
mount -t devtmpfs devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs sysfs /sys
if /bin/k2-slotlog record </slotlog-input; then
    echo slotlog-write-accepted
    if /bin/k2-slotlog record </slotlog-input; then
        echo slotlog-replay-incorrectly-accepted
    else
        echo slotlog-replay-refused
    fi
else
    echo slotlog-write-refused
fi
echo slotlog-fixture-complete
while :; do sleep 60; done
'''
    archive = out / 'slotlog-fixture.cpio'
    archive.write_bytes(prepare.cpio([
        ('init', stat.S_IFREG | 0o755, init, 0, 0),
        ('bin/k2-slotlog', stat.S_IFREG | 0o755, binary.read_bytes(), 0, 0),
        ('slotlog-input', stat.S_IFREG | 0o600, payload, 0, 0),
    ]))
    return archive, payload


def boot_guest(args, out, disk, archive):
    drive = f'file={disk},format=raw,if=none,id=slot,cache=directsync'
    if args.case == 'read-only':
        drive += ',readonly=on'
    bootargs = 'console=ttyAMA0 panic=0'
    if args.case != 'missing-flag':
        bootargs += ' k2_slot_log=1'
    command = [args.qemu, '-M', 'virt', '-cpu', 'cortex-a7', '-smp', '2', '-m', '512',
               '-nodefaults', '-display', 'none', '-monitor', 'none', '-serial', 'stdio',
               '-no-reboot', '-kernel', str(args.image / 'zImage'), '-initrd', str(archive),
               '-append', bootargs, '-drive', drive, '-device', 'virtio-blk-device,drive=slot']
    log = out / 'console.log'
    expected = 'slotlog-test-payload-flushed' if args.case == 'power-cut' else 'slotlog-fixture-complete'
    with log.open('wb') as stream:
        vm = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream)
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if expected in log.read_text(errors='replace'):
                    break
                if vm.poll() is not None:
                    raise RuntimeError('ARM VM exited before the expected checkpoint')
                time.sleep(0.25)
            else:
                raise RuntimeError('ARM VM did not reach the expected B-tail checkpoint')
        finally:
            # Model power loss, without an orderly guest shutdown or filesystem recovery.
            vm.kill()
            vm.wait(timeout=10)
    return log


def verify_result(args, out, disk, slotlog, b_start, before, payload, log):
    after = disk.read_bytes()
    record_start = b_start + slotlog.OFFSET + slotlog.PAGE
    record_end = b_start + slotlog.SLOT_SIZE
    if before[:record_start] != after[:record_start] or before[record_end:] != after[record_end:]:
        raise ValueError('Write escaped the reserved record window')
    text = log.read_text(errors='replace')
    if args.case == 'valid':
        if 'slotlog-write-accepted' not in text or 'slotlog-replay-refused' not in text:
            raise ValueError('Valid ARM write or replay refusal missing')
        if slotlog.recover(after[b_start:record_end]) != payload:
            raise ValueError('Recovered ARM snapshot differs from input')
    elif args.case == 'power-cut':
        if after[b_start + slotlog.OFFSET + slotlog.PAGE:
                 b_start + slotlog.OFFSET + slotlog.PAGE + 16] != b'K2LOGWRITINGv1'.ljust(16, b'\0'):
            raise ValueError('Interrupted zero payload did not retain its one-shot reservation')
        try:
            slotlog.recover(after[b_start:record_end])
        except ValueError:
            pass
        else:
            raise ValueError('Interrupted record was accepted as committed')
        if after[b_start + slotlog.OFFSET + 2 * slotlog.PAGE:
                 b_start + slotlog.OFFSET + 2 * slotlog.PAGE + len(payload)] != payload:
            raise ValueError('Power-cut control did not flush the payload before interruption')
    else:
        if before != after or 'slotlog-write-refused' not in text:
            raise ValueError('Refused ARM case changed its disk or did not report refusal')
    result = {'case': args.case, 'ARM_writer_executed': True, 'outside_record_window_unchanged': True,
              'recovered_after_abrupt_stop': args.case == 'valid',
              'incomplete_commit_rejected': args.case == 'power-cut', 'hardware_tested': False}
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result))


def smoke(args):
    prepare = module('prepare', ROOT / 'compatibility-check/support/prepare-diagnostic.py')
    slotlog = module('slotlog', ROOT / 'compatibility-check/developer/slot-log.py')
    manifest = json.loads((args.image / 'manifest.json').read_text())
    for name in ('zImage', 'kernel.config', 'boot.img'):
        if hashlib.sha256((args.image / name).read_bytes()).hexdigest() != manifest['files'][name]:
            raise ValueError('Diagnostic image checksum mismatch')
    prepare.check_config((args.image / 'kernel.config').read_bytes())
    out = args.output.resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    binary = out / 'k2-slotlog'
    command = [args.cc, '-static', '-O2', '-std=c11', '-Wall', '-Wextra', '-Werror',
               f'-ffile-prefix-map={ROOT}=.']
    if args.case == 'power-cut':
        command += ['-DK2_SLOTLOG_TEST_STOP_AFTER_PAYLOAD']
    subprocess.run(command + ['-o', str(binary), str(ROOT / 'compatibility-check/runtime/diagnostic/slotlog.c')], check=True)
    prepare.check_static_arm(binary.read_bytes())
    disk, b_start, before = prepare_disk(args, out, slotlog)
    archive, payload = prepare_guest_archive(args, out, prepare, slotlog, binary)
    log = boot_guest(args, out, disk, archive)
    verify_result(args, out, disk, slotlog, b_start, before, payload, log)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--qemu', default='qemu-system-arm')
    parser.add_argument('--cc', default='arm-linux-gnueabihf-gcc')
    parser.add_argument('--case', choices=('valid', 'power-cut', 'unarmed', 'bad-prefix',
                                         'wrong-label', 'dirty-window', 'oversized',
                                         'missing-flag', 'read-only'), default='valid')
    args = parser.parse_args()
    try:
        smoke(args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f'B-tail ARM smoke test failed: {error}\n')
