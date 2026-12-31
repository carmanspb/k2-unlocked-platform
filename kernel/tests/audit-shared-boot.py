#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Execute the built ARM device-tree selector with modeled stock handoffs."""
import argparse
import hashlib
import json
import re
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


def check_config(image, payload, tree):
    config = (image.parent / 'kernel.config').read_bytes()
    settings = dict(re.findall(r'^(CONFIG_\w+)=(.*)$', config.decode(), re.M))
    required = (
        'ARM_APPENDED_DTB', 'ARM_ATAG_DTB_COMPAT',
        'ARM_ATAG_DTB_COMPAT_CMDLINE_FROM_BOOTLOADER', 'EFI_PARTITION',
        'MMC', 'MMC_BLOCK', 'MMC_SUNXI', 'DEVTMPFS', 'DEVTMPFS_MOUNT',
        'SQUASHFS', 'SQUASHFS_ZLIB', 'SQUASHFS_ZSTD',
        'BLK_DEV_LOOP', 'OVERLAY_FS', 'BLK_DEV_WRITE_MOUNTED',
        'KEXEC', 'KEXEC_CORE', 'HOTPLUG_CPU', 'AUTO_ZRELADDR', 'SYN_COOKIES', 'IPV6',
        'INPUT_EVDEV', 'INPUT_GPIO_BEEPER', 'INPUT_PWM_BEEPER',
    )
    missing = [symbol for symbol in required if settings.get('CONFIG_' + symbol) != 'y']
    if missing or settings.get('CONFIG_CMDLINE_FORCE', 'n') != 'n':
        raise ValueError(f'Shared kernel boot config mismatch. Required built-ins missing: {missing}. '
                         f"CONFIG_CMDLINE_FORCE={settings.get('CONFIG_CMDLINE_FORCE', 'n')}")
    manifest = json.loads((image.parent / 'manifest.json').read_text())
    compression = re.findall(r'^CONFIG_KERNEL_(GZIP|BZIP2|LZMA|XZ|LZO|LZ4|ZSTD|UNCOMPRESSED)=y$',
                             config.decode(), re.M)
    if len(compression) != 1 or manifest['boot_config'] != {
            'compression': compression[0].lower(),
            'initramfs_source': json.loads(settings.get('CONFIG_INITRAMFS_SOURCE', '""'))}:
        raise ValueError('Boot config in manifest does not match the resolved kernel config')
    for name, data, expected in (
            (image.name, image.read_bytes(), manifest['files'][image.name]),
            ('kernel.config', config, manifest['files']['kernel.config']),
            ('zImage', payload, manifest['zimage_sha256']),
            ('embedded device trees', tree, manifest['dtb_sha256'])):
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f'Artifact digest does not match the build manifest: {name}')


def check_camera_hosts(expect, tree, model):
    for address in ('4101000', '4200000'):
        host = '/soc/usb@' + address
        expect(host, 'status', b'okay\0')
        expect(host, 'k2,log2-irq-threshold', struct.pack('>I', 6 if address == '4101000' else 0))
        if ((host, 'k2,chamber-camera') in tree) != (address == '4101000'):
            raise ValueError(f'{model}: unexpected camera role at {host}')


def check_dsi_pinmux(tree, model):
    dsi = '/soc/dsi@5450000'
    pins = '/soc/pinctrl@2000000/lcd-dsi2lane-k2-pins'
    expected = {
        (dsi, 'pinctrl-names'): b'default\0',
        (dsi, 'pinctrl-0'): tree.get((pins, 'phandle')),
        (pins, 'pins'): b'PD0\0PD1\0PD2\0PD3\0PD4\0PD5\0',
        (pins, 'function'): b'dsi\0',
        (pins, 'drive-strength'): struct.pack('>I', 30),
        (pins, 'bias-disable'): b'',
    }
    for key, value in expected.items():
        if value is None or tree.get(key) != value:
            raise ValueError(f'{model}: invalid DSI pin configuration {key}')


def check_beeper(expect, tree, model):
    pwm = tree['/soc/pwm@2000c00', 'phandle']
    gpio = tree['/soc/pinctrl@2000000', 'phandle']
    expect('/regulator-vdd-cpu', 'pwms', pwm + struct.pack('>3I', 7, 5000, 1))
    expect('/backlight', 'pwms', pwm + struct.pack('>3I', 5, 100000, 1))
    if model == 'k2plus':
        pins = '/soc/pinctrl@2000000/pwm6-pf4-pin'
        expect('/beeper', 'compatible', b'pwm-beeper\0')
        expect('/beeper', 'pwms', pwm + struct.pack('>3I', 6, 250000, 0))
        expect('/beeper', 'beeper-hz', struct.pack('>I', 4000))
        expect('/beeper', 'pinctrl-0', tree[pins, 'phandle'])
        expect(pins, 'pins', b'PF4\0')
        expect(pins, 'function', b'pwm6\0')
    else:
        expect('/beeper', 'compatible', b'gpio-beeper\0')
        expect('/beeper', 'gpios', gpio + struct.pack('>3I', 5, 4, 0))
    if tree.get(('/beeper', 'status'), b'okay\0') != b'okay\0':
        raise ValueError(f'{model}: production beeper is disabled')


def check_board(tree, model, panel, panel_supplies):
    def expect(path, prop, value):
        if tree.get((path, prop)) != value:
            raise ValueError(f'{model}: unexpected {prop} at {path}')

    def supply(path, prop, regulator):
        phandle = tree.get((regulator, 'phandle'))
        if phandle is None:
            raise ValueError(f'{model}: missing regulator phandle at {regulator}')
        expect(path, prop, phandle)

    expected_board = ('creality,' + model).encode()
    boards = {b'creality,k2plus', b'creality,k2pro', b'creality,k2'}
    compatible = tree['/', 'compatible'].split(b'\0')
    if boards.intersection(compatible) != {expected_board}:
        raise ValueError(f'{model}: invalid board identity')
    check_decoder(tree, model)
    if model == 'k2plus' and (panel, 'creality,stock-gc9503-rgb') in tree:
        raise ValueError('Diagnostic RGB override blocks shared SPI panel selection')
    emmc = '/soc/mmc@4022000'
    expect('/aliases', 'mmc0', emmc.encode() + b'\0')
    expect(emmc, 'status', b'okay\0')
    expect(emmc, 'non-removable', b'')
    check_peripheral_buses(expect, tree)
    expect(emmc, 'bus-width', struct.pack('>I', 4))
    if b'allwinner,sun20i-d1-emmc' not in tree[emmc, 'compatible'].split(b'\0'):
        raise ValueError(f'{model}: unexpected eMMC controller')
    supply(emmc, 'vmmc-supply', '/regulator-3v3')
    supply(emmc, 'vqmmc-supply', '/regulator-1v8')
    check_camera_hosts(expect, tree, model)
    check_beeper(expect, tree, model)
    bus = '/soc/i2c@2502c00'
    touch = bus + '/touchscreen@14'
    expect(bus, 'status', b'okay\0')
    expect(touch, 'compatible', b'goodix,gt911\0')
    expect(touch, 'reg', struct.pack('>I', 0x14))
    expect(touch, 'interrupts', struct.pack('>3I', 4, 15, 2))
    gpio = tree['/soc/pinctrl@2000000', 'phandle']
    if model in ('k2pro', 'k2'):
        expect(panel, 'nv-reset-gpios', gpio + struct.pack('>3I', 3, 19, 0))
    expect(touch, 'interrupt-parent', gpio)
    expect(touch, 'reset-gpios', gpio + struct.pack('>3I', 4, 14, 0))
    supply(touch, 'AVDD28-supply', '/regulator-3v3')
    supply(touch, 'VDDIO-supply', '/regulator-3v3')
    panel_board = b'creality,k2pro' if model == 'k2' else expected_board
    expect(panel, 'compatible', panel_board + b'-panel\0')
    for prop in panel_supplies:
        supply(panel, prop, '/regulator-3v3')


def check_peripheral_buses(expect, tree):
    for port in (2, 3, 5):
        uart = f'/soc/serial@{0x2500000 + 0x400 * port:x}'
        expect('/aliases', 'serial' + str(port), uart.encode() + b'\0')
        expect(uart, 'status', b'okay\0')
    sdio = '/soc/mmc@4021000'
    expect(sdio, 'status', b'okay\0')
    expect(sdio, 'cap-sdio-irq', b'')
    expect(sdio, 'mmc-pwrseq', tree['/wifi-pwrseq', 'phandle'])


def check_decoder(tree, model):
    node = '/soc/video-codec@1c0e000'
    pool = '/reserved-memory/video-decoder-pool'
    ccu = tree['/soc/clock-controller@2001000', 'phandle']
    expected = {
        (node, 'compatible'): b'allwinner,sun20i-d1-video-engine\0',
        (node, 'reg'): struct.pack('>2I', 0x01c0e000, 0x2000),
        (node, 'interrupts'): struct.pack('>3I', 0, 66, 4),
        (node, 'clocks'): b''.join(ccu + struct.pack('>I', n) for n in (36, 35, 49)),
        (node, 'clock-names'): b'ahb\0mod\0ram\0',
        (node, 'resets'): ccu + struct.pack('>I', 5),
        (node, 'memory-region'): tree[pool, 'phandle'],
        (pool, 'compatible'): b'shared-dma-pool\0',
        (pool, 'reusable'): b'',
        (pool, 'size'): struct.pack('>I', 64 << 20),
        (pool, 'alignment'): struct.pack('>I', 4 << 20),
        (pool, 'alloc-ranges'): struct.pack('>2I', 0x40000000, 0x10000000),
    }
    for key, value in expected.items():
        if tree.get(key) != value:
            raise ValueError(f'{model}: decoder configuration mismatch: {key}')
    if (pool, 'reg') in tree or (pool, 'linux,cma-default') in tree:
        raise ValueError(f'{model}: decoder pool must be dynamic and separate from default CMA')


def memory_reservations(tree):
    offset = struct.unpack_from('>I', tree, 16)[0]
    entries = []
    while offset + 16 <= len(tree):
        address, size = struct.unpack_from('>QQ', tree, offset)
        if size == 0:
            return entries
        entries.append((address, size))
        offset += 16
    raise ValueError('Truncated device-tree reservation table')


def add_test_reservations(tree):
    # Firmware code/data and a bootloader-selected display allocation.
    entries = ((0x41900000, 0x200000), (0x41b00000, 0x100000),
               (0x41c00000, 0x400000), (0x5c000000, 0x180000))
    extra = b''.join(struct.pack('>QQ', *entry) for entry in entries)
    offset = struct.unpack_from('>I', tree, 16)[0]
    result = bytearray(tree[:offset] + extra + tree[offset:])
    for field in (4, 8, 12):
        value = struct.unpack_from('>I', tree, field)[0]
        struct.pack_into('>I', result, field, value + len(extra))
    return bytes(result)


def emulate_selection(payload, incoming, end, passed, symbols):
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
    selected_bytes = bytes(machine.mem_read(address, size))
    return selected_bytes


def audit_selection_cases(tree, embedded, base, payload, end, prepare, passed, symbols, parse_tree):
    def truncate(blob):
        if tree.count(blob) != 1:
            raise ValueError('Cannot isolate embedded device tree')
        # Keep the parent valid while its embedded FDT claims absent bytes.
        invalid = blob[:4] + struct.pack('>I', len(blob) + 1) + blob[8:]
        return payload[:end] + tree.replace(blob, invalid, 1)

    cases = (
        ('F021 compatible', base, '', 'creality,k2', payload),
        ('F021 ST7701', tree, ' k2_compat_model=k2 ' + PRO_PANEL, 'creality,k2', payload),
        ('F021 NV3049', tree, ' k2_compat_model=k2 lcm_id=nv3049_mipi_tjc39_480_800', 'creality,k2', payload),
        ('near-match model', tree, ' xk2_compat_model=k2 ' + PRO_PANEL, 'creality,k2pro', payload),
        ('Pro model suffix', tree, ' k2_compat_model=k2-pro ' + PRO_PANEL, 'creality,k2pro', payload),
        ('truncated F021 tree', tree, ' k2_compat_model=k2', None, truncate(base)),
        ('Plus handoff', tree, ' k2_compat_model=k2-plus', 'creality,k2plus', payload),
        ('GC9503 handoff', tree, ' lcm_id=gc9503cv_ue_480_800', 'creality,k2plus', payload),
        ('ST7701 Pro handoff', embedded, ' ' + PRO_PANEL, 'creality,k2pro', payload),
        *((variant, tree, f' lcm_id=st7701_9bit_spi_{variant}_480_800', 'creality,k2plus', payload)
          for variant in ('dc', 'tjc', 'tjc_lc', 'tjc_lc6')),
        ('NV3049 handoff', tree, ' lcm_id=nv3049_mipi_tjc39_480_800', 'creality,k2pro', payload),
        ('unknown panel', tree, ' lcm_id=unrecognized', 'creality,k2plus', payload),
        ('near-match panel token', tree, ' x' + PRO_PANEL, 'creality,k2plus', payload),
        ('Plus identity with Pro panel', tree, ' k2_compat_model=k2-plus ' + PRO_PANEL, 'creality,k2pro', payload),
        ('Pro identity with non-Pro panel', embedded, ' lcm_id=unrecognized', 'creality,k2pro', payload),
        ('truncated embedded Pro tree', tree, ' ' + PRO_PANEL, None, truncate(embedded)),
    )
    for label, incoming_tree, panel, expected, test_payload in cases:
        command = ('root=/dev/mmcblk0p7 rootfstype=squashfs init=/sbin/init '
                   'k2_compatibility=1 k2_slot_log=1' + panel)
        incoming = add_test_reservations(
            prepare['appended_slot_log_tree'](incoming_tree, command_line=command))
        selected_bytes = emulate_selection(test_payload, incoming, end, passed, symbols)
        if expected is None:
            if selected_bytes != test_payload[end:]:
                raise ValueError('Invalid tree changed the default appended tree')
            print(f'{label}: selector left the appended tree unchanged')
            continue
        missing = set(memory_reservations(incoming)) - set(memory_reservations(selected_bytes))
        if missing:
            raise ValueError(f'{label}: bootloader memory reservations were lost: {missing}')
        selected = properties(parse_tree(selected_bytes))
        if (expected.encode() not in selected[('/', 'compatible')].split(b'\0') or
                selected.get(('/chosen', 'bootargs')) != command.encode() + b'\0' or
                ('/', 'creality,k2pro-dtb') in selected or ('/', 'creality,k2-dtb') in selected):
            raise ValueError(f'Unexpected selection or boot arguments for {label}')
        repeated = emulate_selection(test_payload, selected_bytes, end, passed, symbols)
        if memory_reservations(repeated) != memory_reservations(selected_bytes):
            raise ValueError(f'{label}: repeated handoff changed the reservations')
        print(f'{label}: {expected} selected with boot arguments and reservations preserved')


def audit(image, compressed_elf):
    boot = image.read_bytes()
    payload = boot[PAGE:PAGE + struct.unpack_from('<I', boot, 8)[0]]
    end = struct.unpack_from('<I', payload, 44)[0]
    tree = payload[end:]
    check_config(image, payload[:end], tree)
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
    prepare = runpy.run_path(str(ROOT / 'compatibility-check/support/prepare-diagnostic.py'))
    parse_tree = runpy.run_path(str(ROOT / 'shared/device_tree.py'))['tree_description']
    plus = properties(parse_tree(tree))
    embedded = plus['/', 'creality,k2pro-dtb']
    base = plus['/', 'creality,k2-dtb']
    pro = properties(parse_tree(embedded))
    for name, compiled in (('Plus', tree), ('Pro', embedded), ('K2', base)):
        if (0x41900000, 0x700000) not in memory_reservations(compiled):
            raise ValueError(f'{name}: missing stock secure-firmware RAM reservation')
    check_board(plus, 'k2plus', '/panel', ('power-supply',))
    dsi = '/soc/dsi@5450000'
    if pro.get((dsi, 'status')) != b'okay\0':
        raise ValueError('K2 Pro DSI controller is disabled')
    top = pro['/soc/tcon-top@5460000', 'phandle']
    ccu = pro['/soc/clock-controller@2001000', 'phandle']
    clocks = ccu + struct.pack('>I', 111) + top + struct.pack('>I', 2)
    if (pro.get((dsi, 'clock-names')) != b'bus\0mod\0' or
            pro.get((dsi, 'clocks')) != clocks):
        raise ValueError('K2 Pro DSI needs its bus clock and the TCON TOP DSI gate')
    check_dsi_pinmux(pro, 'k2pro')
    check_board(pro, 'k2pro', dsi + '/panel@0', ('VCC-supply', 'IOVCC-supply'))
    k2 = properties(parse_tree(base))
    check_dsi_pinmux(k2, 'k2')
    check_board(k2, 'k2', dsi + '/panel@0', ('VCC-supply', 'IOVCC-supply'))
    expected = {**pro, ('/', 'model'): b'Creality K2\0', ('/', 'compatible'): b'creality,k2\0allwinner,sun8i-t113s\0'}
    if k2 != expected:
        raise ValueError('F021 wiring differs from the shared DSI board')
    print('All compiled device trees match the expected board wiring')

    audit_selection_cases(tree, embedded, base, payload, end, prepare, passed, symbols, parse_tree)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--compressed-elf', type=Path, required=True)
    args = parser.parse_args()
    audit(args.image, args.compressed_elf)
