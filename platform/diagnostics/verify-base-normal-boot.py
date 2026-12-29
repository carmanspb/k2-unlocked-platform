#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Verify the Base normal-boot envelope in an isolated real ARM kernel guest.

Models stock bootm's DTB load and chosen bootargs fixup at the actual header
addresses. Does not emulate the stock U-Boot binary, install, mount a
production rootfs, or qualify the physical printer.
"""
import argparse
import json
from pathlib import Path
import re
import runpy
import subprocess
import time

HERE = Path(__file__).resolve().parent
PROOF = runpy.run_path(str(HERE / 'prepare-base-normal-boot.py'))
PARTS = PROOF['image_parts']
DIGEST = PROOF['digest']
CASES = (
    ('plus', 'gc9503cv_ue_480_800', 'Creality K2 Plus', 'B'),
    ('pro', 'st7701_9bit_mipi_tjc_480_800', 'Creality K2 Pro', 'B'),
    ('base', 'st7701_9bit_mipi_tjc_480_800', 'Creality K2', 'A'),
    ('base', 'st7701_9bit_mipi_tjc_480_800', 'Creality K2', 'B'),
    ('base', 'nv3049_mipi_tjc39_480_800', 'Creality K2', 'A'),
    ('base', 'nv3049_mipi_tjc39_480_800', 'Creality K2', 'B'),
)


def build_entry(entry, work):
    # Use Scribbler's existing non-secure ARM entry, only changing the
    # addressed payload and FDT to the stock Android header load positions.
    source = entry.read_text()
    for original, stock in (('0x44000000', '0x40008000'), ('0x40000100', '0x42800000')):
        if source.count(original) != 1:
            raise ValueError('Unsupported Scribbler ARM entry layout')
        source = source.replace(original, stock)
    (work / 'entry.S').write_text(source)
    subprocess.run(['arm-linux-gnueabihf-as', 'entry.S', '-o', 'entry.o'], cwd=work, check=True)
    subprocess.run(['arm-linux-gnueabihf-objcopy', '-O', 'binary', 'entry.o', 'stub'], cwd=work, check=True)


def boot(qemu, image, entry, row, panel, expected, slot, rgb):
    row.mkdir()
    payload, _, outer, _, _ = PARTS(image)
    (row / 'z').write_bytes(payload)
    (row / 'args').write_bytes(outer)
    partition = {'A': 6, 'B': 7}[slot]
    root = f'/dev/mmcblk0p{partition}'
    args = ('console=ttyS0,115200 earlycon=uart8250,mmio32,0x02500000 loglevel=8 '
            f'maxcpus=1 root={root} rootfstype=ext4 rw init=/sbin/init rootwait lcm_id={panel}')
    subprocess.run(['fdtput', '-t', 's', row / 'args', '/chosen', 'bootargs', args], check=True)
    machine = 'creality-t113,screen=480x800,panel=' + ('rgb' if rgb else 'dsi') + ',wifi=none,backlight=5:PF0:low'
    command = [str(qemu), '-M', machine, '-nodefaults', '-display', 'none',
               '-serial', 'stdio', '-nic', 'none', '-no-reboot',
               '-device', 'loader,file=z,addr=0x40008000,force-raw=on',
               '-device', 'loader,file=args,addr=0x42800000,force-raw=on',
               '-device', f'loader,file={entry},addr=0x4b000000,cpu-num=0,force-raw=on']
    serial = row / 'serial.log'
    with serial.open('wb') as out, subprocess.Popen(command, cwd=row, stdout=out,
                                                     stderr=subprocess.STDOUT) as proc:
        try:
            deadline = time.monotonic() + 20
            while proc.poll() is None and time.monotonic() < deadline:
                log = serial.read_text(errors='replace')
                if f'Waiting for root device {root}' in log and f'k2-panel-enabled={panel}' in log:
                    break
                time.sleep(.1)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    log = serial.read_text(errors='replace')
    models = re.findall(r'Machine model: ([^\r\n]+)', log)
    normal_args = re.findall(r'Kernel command line: ([^\r\n]+)', log)
    errors = []
    if models != [expected]:
        errors.append('wrong model')
    if normal_args != [args] or any(arg.startswith('k2_compat') for arg in args.split()):
        errors.append('wrong normal arguments')
    if f'k2-panel-enabled={panel}' not in log:
        errors.append('panel driver not selected')
    if f'Waiting for root device {root}' not in log:
        errors.append('normal root wait missing')
    if any(x in log for x in ('Kernel panic', 'Oops:', 'Internal error:', 'BUG:')):
        errors.append('kernel fault')
    return dict(expected_model=expected, observed_models=models, normal_args=normal_args,
                root_slot=slot, panel=panel, image_sha256=DIGEST(image),
                kernel_payload_sha256=DIGEST(payload), errors=errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('qemu', type=Path)
    parser.add_argument('scribbler_entry', type=Path, help='Scribbler tools/k2-kernel/entry.S')
    parser.add_argument('image', type=Path)
    parser.add_argument('logs', type=Path)
    parser.add_argument('--expected-sha256', required=True)
    args = parser.parse_args()
    image = PROOF['read_image'](args.image)
    derived, receipt = PROOF['base_normal_boot'](image, args.expected_sha256, 'F021')
    logs = args.logs.resolve()
    logs.mkdir(parents=True, exist_ok=False)
    build_entry(args.scribbler_entry.resolve(), logs)
    results = []
    for model, panel, expected, slot in CASES:
        row = logs / f'{model}-{panel}-{slot}'
        result = boot(args.qemu.resolve(), derived if model == 'base' else image,
                      logs / 'stub', row, panel, expected, slot, model == 'plus')
        print(json.dumps(result), flush=True)
        results.append(result)
    receipt['normal_boot_cases'] = results
    (logs / 'result.json').write_text(json.dumps(receipt, indent=2) + '\n')
    return int(any(row['errors'] for row in results))


if __name__ == '__main__':
    raise SystemExit(main())
