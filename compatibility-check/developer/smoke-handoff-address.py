#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check an image's real header addresses on QEMU virt, without printer access."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import time


def build_entry(args, out, length, address):
    # QEMU initially loads at 0x40010000. Reproduce stock's 0x40008000 entry.
    source = out / 'entry.S'
    source.write_text(f'''.syntax unified
.arm
.global _start
_start:
 ldr r3, =0x40010000
 ldr r4, =0x40008000
 ldr r5, ={length}
1:
 ldr r6, [r3], #4
 str r6, [r4], #4
 subs r5,r5,#4
 bne 1b
 mov r0,#0
 ldr r1,=0x1029
 ldr r2,={address:#x}
 ldr pc,=0x40008000
''')
    subprocess.run([args.cross_compile + 'as', '-o', str(out / 'entry.o'), str(source)], check=True)
    subprocess.run([args.cross_compile + 'objcopy', '-O', 'binary', str(out / 'entry.o'),
                    str(out / 'entry.bin')], check=True)


def checked_image(args):
    image = args.image.read_bytes()
    if image[:8] != b'ANDROID!':
        raise ValueError('Expected Android boot image')
    length, entry = struct.unpack_from('<II', image, 8)
    address = struct.unpack_from('<Q', image, 1652)[0]
    if entry != 0x40008000 or length % 4 or not 0x40000000 <= address < 0x43000000:
        raise ValueError('Unsupported image geometry')
    return image, length, entry, address


def smoke(args):
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    image, length, entry, address = checked_image(args)
    payload = out / 'payload.bin'
    payload.write_bytes(image[2048:2048 + length])
    tree = out / 'virt.dtb'
    common = [args.qemu, '-M', 'virt', '-cpu', 'cortex-a7', '-smp', '2', '-m', '512',
              '-nodefaults', '-display', 'none', '-no-reboot', '-kernel', str(payload)]
    dump = common.copy()
    dump[dump.index('virt')] = f'virt,dumpdtb={tree}'
    subprocess.run(dump + ['-append', 'console=ttyAMA0 rdinit=/init '
                          'init=/k2-diagnostic-no-fallback panic=0 k2_handoff_address_probe=1'],
                   check=True, capture_output=True, timeout=15)
    build_entry(args, out, length, address)
    console = out / 'console.log'
    command = common + ['-monitor', 'stdio', '-serial', f'file:{console}',
                        '-device', f'loader,file={tree},addr={address:#x},force-raw=on',
                        '-device', f'loader,file={out / "entry.bin"},addr=0x41000000,force-raw=on',
                        '-device', 'loader,addr=0x41000000,cpu-num=0']
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 20
        while process.poll() is None and time.monotonic() < deadline:
            if console.exists() and b'diagnostic-startup-complete' in console.read_bytes():
                break
            time.sleep(0.1)
        dump_path = out / 'dtb-after.bin'
        commands = f'pmemsave {address:#x} 256 "{dump_path}"\nquit\n'
        monitor, _ = process.communicate(commands.encode(), timeout=5)
        (out / 'monitor.log').write_bytes(monitor)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    log = console.read_bytes() if console.exists() else b''
    after = dump_path.read_bytes() if dump_path.exists() else b''
    result = {'kernel_entry': hex(entry), 'passed_FDT': hex(address),
              'diagnostic_startup_complete': b'diagnostic-startup-complete' in log,
              'passed_FDT_marker_retained': b'k2_handoff_address_probe=1' in log,
              'DTB_prefix_preserved': after == tree.read_bytes()[:256],
              'scope': 'candidate payload and header addresses on QEMU virt; not T113 hardware qualification'}
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    return all(result[key] for key in ('diagnostic_startup_complete',
                                      'passed_FDT_marker_retained', 'DTB_prefix_preserved'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--qemu', default='qemu-system-arm')
    parser.add_argument('--cross-compile', default='arm-linux-gnueabihf-')
    raise SystemExit(0 if smoke(parser.parse_args()) else 1)
