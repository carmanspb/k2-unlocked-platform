#!/usr/bin/env python3
"""Execute the built ARM device-tree selector with modeled stock handoffs."""
import argparse
from pathlib import Path
import runpy
import struct
import subprocess
import tempfile

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R4, UC_ARM_REG_R7, UC_ARM_REG_R8

ROOT = Path(__file__).resolve().parents[2]
PAGE = 2048
LOAD = 0x40008000
PRO_PANEL = 'lcm_id=st7701_9bit_mipi_tjc_480_800'


def properties(description):
    return {(path, name): bytes.fromhex(value) for path, name, value in description['properties']}


def audit(image, compressed_elf):
    boot = image.read_bytes()
    payload = boot[PAGE:PAGE + struct.unpack_from('<I', boot, 8)[0]]
    end = struct.unpack_from('<I', payload, 44)[0]
    tree = payload[end:]
    passed = struct.unpack_from('<Q', boot, 1652)[0]
    with tempfile.TemporaryDirectory() as directory:
        raw = Path(directory) / 'zImage'
        subprocess.run(['arm-linux-gnueabihf-objcopy', '-O', 'binary', '-R', '.comment', '-S',
                        str(compressed_elf), str(raw)], check=True)
        if raw.read_bytes() != payload[:end]:
            raise ValueError('Compressed ELF does not match the shared kernel image')

    nm = subprocess.check_output(['arm-linux-gnueabihf-nm', '-an', str(compressed_elf)], text=True)
    symbols = {name: int(address, 16) for address, _, name in
               (row.split() for row in nm.splitlines() if len(row.split()) == 3)}
    if symbols['_edata'] != end:
        raise ValueError('ARM appended device-tree boundary differs from the build')
    prepare = runpy.run_path(str(ROOT / 'compatibility-check/build/prepare-diagnostic.py'))
    baseline = runpy.run_path(str(ROOT / 'compatibility-check/runtime/baseline.py'))
    for expected, panel in (('creality,k2plus', ''), ('creality,k2plus', ' x' + PRO_PANEL),
                            ('creality,k2pro', ' ' + PRO_PANEL)):
        command = 'root=/dev/mmcblk0p7 k2_slot_log=1 k2_trial=1' + panel
        incoming = prepare['appended_slot_log_tree'](tree, command_line=command)
        machine = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        machine.mem_map(0x40000000, 0x3000000)
        machine.mem_write(LOAD, payload)
        machine.mem_write(passed, incoming)
        machine.reg_write(UC_ARM_REG_R4, LOAD | 1)
        machine.reg_write(UC_ARM_REG_R7, 0x1029)
        machine.reg_write(UC_ARM_REG_R8, passed)
        stop = LOAD + symbols['dtb_check_done']
        machine.emu_start(LOAD + symbols['restart'], stop, count=5000000)
        address = machine.reg_read(UC_ARM_REG_R8)
        if machine.reg_read(UC_ARM_REG_PC) != stop or address != LOAD + end:
            raise ValueError('ARM selector did not hand off the appended tree')
        size = int.from_bytes(machine.mem_read(address + 4, 4), 'big')
        selected = properties(baseline['tree_description'](bytes(machine.mem_read(address, size))))
        if (expected.encode() not in selected[('/', 'compatible')].split(b'\0') or
                selected.get(('/chosen', 'bootargs')) != command.encode() + b'\0' or
                ('/', 'creality,k2pro-dtb') in selected):
            raise ValueError(f'Unexpected selection or boot arguments for {expected}')
        print(f'{expected}: selected by ARM code with boot arguments preserved')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--compressed-elf', type=Path, required=True)
    args = parser.parse_args()
    audit(args.image, args.compressed_elf)
