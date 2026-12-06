#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Trace compiled RTC probe/time paths with modeled services; never accesses hardware."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import zlib

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_C13_C0_3

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {
    'drivers/rtc/rtc-sun6i.c': '73495fc4b7f2822b70d8f546bbaaf0911d3c935d30ade0f34c1c14d0f5c94b58',
    'drivers/clk/sunxi-ng/ccu-sun6i-rtc.c': 'f62e721b66c9331658414b0ff0ac4799dd5bee7d1fbf49dd09d2c11db695cc03',
    'drivers/rtc/class.c': '59f6401c622e153689cd9b2e3363a984ee5787ed9c50e7c7f38280898b0a43ca',
    'drivers/rtc/interface.c': 'dc18e82cc747c47cdcef927fdec76e0b06671367db24fef8d0e2d2c2ff6c6d67',
    'include/linux/rtc.h': '978684879196e789aa734a58bc2a1b15d51d64a3a7f10d93eaad441ec1179438'}
RTC = 0x07090000
RAM = 0x52000000
STOP = RAM + 0x7fff0
ALARM_WRITES = [(0x20, 0), (0x28, 0), (0x2c, 0), (0x44, 0),
                (0x48, 0), (0x30, 1), (0x4c, 1), (0x50, 0)]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check_conversion_cases(u, symbols, flags, day, hms, sentinel, writes, results):
    import datetime
    from unicorn.arm_const import UC_ARM_REG_R1

    for operation in ('gettime', 'settime', 'setalarm'):
        if flags == 3 and day == 0 and operation != 'gettime':
            continue  # Outside the advertised range; core rejects it.
        epoch = datetime.datetime(2020 if flags == 3 else 1970, 1, 1,
                                  tzinfo=datetime.timezone.utc)
        expected = epoch + datetime.timedelta(days=day - (flags == 3),
                                              hours=23, minutes=59, seconds=58)
        tm = struct.pack('<9i', 58, 59, 23, expected.day, expected.month - 1,
                         expected.year - 1900, 0, 0, 0)
        argument = RAM + 0x20000
        u.mem_write(argument, b'\x01\0\0\0' + tm if operation == 'setalarm' else tm)
        writes.clear()
        u.reg_write(UC_ARM_REG_R0, RAM)
        u.reg_write(UC_ARM_REG_R1, argument)
        u.reg_write(UC_ARM_REG_SP, RAM + 0x70000)
        u.reg_write(UC_ARM_REG_LR, STOP)
        u.emu_start(symbols['sun6i_rtc_' + operation], STOP, count=100000)
        invalid = flags == 3 and day == 0
        expected_return = 0xffffffea if invalid else 0
        if u.reg_read(UC_ARM_REG_PC) != STOP or u.reg_read(UC_ARM_REG_R0) != expected_return:
            raise ValueError('Compiled RTC conversion failed to return as expected')
        if operation == 'gettime':
            expected_writes = []
            if not invalid and bytes(u.mem_read(argument, 24)) != tm[:24]:
                raise ValueError('Compiled RTC date differs from the expected epoch')
        elif operation == 'settime':
            expected_writes = [(0x14, hms), (0x10, day)]
        else:
            expected_writes = [(0x30, 1), (0x28, 0), (0x2c, 0), (0x50, 0),
                               (0x20, 0), (0x24, 0), (0x20, day), (0x24, hms),
                               (0x28, 1), (0x2c, 1), (0x50, 1)]
        if writes != expected_writes or bytes(u.mem_read(RTC + 0x100, 32)) != sentinel:
            raise ValueError('RTC conversion register writes differ from the reviewed path')
        results.append({'flags': flags, 'raw_day': day, 'operation': operation,
                        'GP_storage_preserved': True})


def audit_time_conversion(data, segments, ranges, symbols, functions):
    """Execute compiled time/alarm paths with synthetic, stable registers."""
    u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    for low, high in ranges:
        u.mem_map(low, high - low)
    for _, offset, address, _, filesz, _, _, _ in segments:
        u.mem_write(address, data[offset:offset + filesz])
    u.mem_map(RTC, 4096)
    u.mem_map(RAM, 0x80000)
    u.reg_write(UC_ARM_REG_C13_C0_3, RAM + 0x50000)
    # Layouts are pinned to this ARM kernel. Getter/setter behavior checks them.
    u.mem_write(RAM + 0x40, struct.pack('<I', RAM + 0x10000))
    u.mem_write(RAM + 0x10008, struct.pack('<I', RTC))
    sentinel = bytes(range(32))
    u.mem_write(RTC + 0x100, sentinel)
    writes = []
    modeled = {'arm_heavy_mb', '_raw_spin_lock_irqsave',
               '_raw_spin_unlock_irqrestore', 'usleep_range_state'}

    def code(uc, address, length, opaque):
        if any(name in modeled for name in functions.get(address, [])):
            uc.reg_write(UC_ARM_REG_R0, 0)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def write(uc, access, address, length, value, opaque):
        if RTC <= address < RTC + 4096:
            if length != 4 or not (address + length <= RTC + 0x100 or address >= RTC + 0x120):
                raise ValueError('Time conversion wrote GP/recovery storage')
            writes.append((address - RTC, value))
        elif not (RAM <= address and address + length <= RAM + 0x80000):
            raise ValueError('Time conversion wrote outside synthetic RAM/registers')

    u.hook_add(UC_HOOK_CODE, code)
    u.hook_add(UC_HOOK_MEM_WRITE, write)
    days = (0, 1, 2, 59, 60, 61, 365, 366, 367, 1461, 1462,
            2524, 29219, 29220, 29221, 65379, 65534, 65535)
    results = []
    hms = (23 << 16) | (59 << 8) | 58
    for flags in (1, 3):
        for day in days:
            u.mem_write(RAM + 0x10018, struct.pack('<I', flags))
            u.mem_write(RTC, bytes(256))
            u.mem_write(RTC + 0x10, struct.pack('<II', day, hms))
            check_conversion_cases(u, symbols, flags, day, hms, sentinel, writes, results)
    return {'cases': results, 'modeled_services': sorted(modeled),
            'scope': 'Compiled get/set time and set-alarm with stable synthetic registers; '
                     'barriers, spinlocks and sleep are modeled. RTC core range enforcement, '
                     'busy/timeouts, interrupts and physical hardware are not qualified.'}


def kernel_layout(args, data):
    symbols = {}
    functions = {}
    for line in subprocess.check_output(['arm-linux-gnueabihf-nm', '-n', str(args.vmlinux)], text=True).splitlines():
        fields = line.split()
        if len(fields) == 3:
            value = int(fields[0], 16)
            symbols[fields[2]] = value
            if fields[1] in 'tTwW':
                functions.setdefault(value, []).append(fields[2])
    if any(name in symbols for name in ('sun6i_rtc_nvmem_write', 'sun6i_rtc_nvmem_read',
                                       'sun6i_rtc_nvmem_cfg', 'devm_rtc_nvmem_register')):
        raise ValueError('RTC NVMEM implementation remains linked')
    entry = symbols['sun6i_rtc_probe']
    phoff = struct.unpack_from('<I', data, 28)[0]
    size, count = struct.unpack_from('<HH', data, 42)
    segments = [struct.unpack_from('<8I', data, phoff + i * size) for i in range(count)]
    segments = [segment for segment in segments if segment[0] == 1]
    ranges = []
    for low, high in sorted((segment[2] & ~4095, (segment[2] + segment[5] + 4095) & ~4095)
                            for segment in segments):
        if ranges and low <= ranges[-1][1]:
            ranges[-1] = (ranges[-1][0], max(high, ranges[-1][1]))
        else:
            ranges.append((low, high))
    if sum(high - low for low, high in ranges) > 128 * 1024 * 1024:
        raise ValueError('Unexpected kernel virtual layout')
    return symbols, functions, entry, segments, ranges


def probe_callbacks(functions, entry, returns, allowed_actual, writes, calls, ranges):
    def code(uc, address, length, opaque):
        if address == STOP:
            uc.emu_stop()
            return
        names = functions.get(address, [])
        if address == entry or not names:
            return
        name = next((name for name in names if name in returns), names[0])
        if name in returns:
            if name == 'of_machine_compatible_match':
                table = uc.reg_read(UC_ARM_REG_R0)
                pointer, terminator = struct.unpack('<II', uc.mem_read(table, 8))
                if terminator:
                    raise ValueError('Unexpected RTC board-match table')
                if bytes(uc.mem_read(pointer, 16)) != b'creality,k2plus\0':
                    raise ValueError('RTC epoch quirk checked an unexpected board identity')
            calls.append(name)
            uc.reg_write(UC_ARM_REG_R0, returns[name] & 0xffffffff)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        elif not any(name in allowed_actual for name in names):
            raise ValueError('Unexpected RTC probe call: ' + ','.join(names))

    def write(uc, access, address, length, value, opaque):
        if RTC <= address < RTC + 4096:
            if length != 4 or not (address + length <= RTC + 0x100 or address >= RTC + 0x120):
                raise ValueError('RTC general-purpose/recovery storage write')
            writes.append((address - RTC, value))
        elif not (RAM <= address and address + length <= RAM + 0x80000 or
                  any(low <= address and address + length <= high for low, high in ranges)):
            raise ValueError('Unexpected write outside modeled RTC/RAM')
    return code, write


def audit_probe_case(case, data, segments, ranges, functions, entry):
    u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    for low, high in ranges:
        u.mem_map(low, high - low)
    for _, offset, address, _, filesz, memsz, _, _ in segments:
        if filesz > memsz or offset + filesz > len(data):
            raise ValueError('Invalid kernel ELF segment')
        u.mem_write(address, data[offset:offset + filesz])
    u.mem_map(RTC, 4096)
    u.mem_map(RAM, 0x80000)
    # Model the current-task pointer used by ARM stack-canary checks.
    u.reg_write(UC_ARM_REG_C13_C0_3, RAM + 0x50000)
    sentinel = bytes(range(32))
    u.mem_write(RTC + 0x100, sentinel)
    u.reg_write(UC_ARM_REG_R0, RAM + 0x10000)
    u.reg_write(UC_ARM_REG_SP, RAM + 0x70000)
    u.reg_write(UC_ARM_REG_LR, STOP)
    writes, calls = [], []
    returns = {'devm_clk_get_optional': RAM + 0x40000 if case == 'success-with-bus-clock' else 0,
               '__devm_add_action': 0, 'devm_kmalloc': RAM + 0x20000,
               'devm_platform_ioremap_resource': RTC, 'sun6i_rtc_ccu_probe': 0,
               'of_device_get_match_data': 1,
               'of_machine_compatible_match': 0 if case == 'success-other-board' else 1, 'platform_get_irq': -22 if case == 'IRQ-error' else 144,
               'devm_request_threaded_irq': 0, 'clk_prepare': 0, 'clk_enable': 0,
               'device_set_wakeup_capable': 0, 'device_wakeup_enable': 0, 'arm_heavy_mb': 0,
               'devm_rtc_allocate_device': RAM + 0x30000,
               '__devm_rtc_register_device': -22 if case == 'registration-error' else 0}
    allowed_actual = {'memset', '__memzero', 'memcpy', 'clk_prepare_enable'}

    code, write = probe_callbacks(functions, entry, returns, allowed_actual, writes, calls, ranges)
    u.hook_add(UC_HOOK_CODE, code)
    u.hook_add(UC_HOOK_MEM_WRITE, write)
    u.emu_start(entry, STOP, count=100000)
    expected = [] if case == 'IRQ-error' else ALARM_WRITES
    expected_result = 0 if case.startswith('success') else 0xffffffea
    if (u.reg_read(UC_ARM_REG_PC) != STOP or u.reg_read(UC_ARM_REG_R0) != expected_result or
            writes != expected or bytes(u.mem_read(RTC + 0x100, 32)) != sentinel or
            calls.count('sun6i_rtc_ccu_probe') != 1):
        raise ValueError('RTC probe trace did not match the reviewed path: ' + case)
    expected_flags = 1 if case == 'success-other-board' else 3
    if struct.unpack('<I', u.mem_read(RAM + 0x20018, 4))[0] != expected_flags:
        raise ValueError('RTC epoch quirk did not respect the modeled board identity')
    return {'GP_storage_preserved': True, 'MMIO_writes': writes,
                     'epoch_flags': expected_flags, 'modeled_calls': calls}


def audit(args):
    for name, expected in SOURCES.items():
        if digest((args.source / name).read_bytes()) != expected:
            raise ValueError('RTC source differs from the reviewed Linux 6.18.66 files')
    spec = importlib.util.spec_from_file_location('prepare', ROOT / 'compatibility-check/support/prepare-diagnostic.py')
    prepare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prepare)
    data = args.vmlinux.read_bytes()
    prepare.check_static_arm(data)
    config = prepare.embedded_config(data)
    if b'CONFIG_K2_MINIMAL_LINUX=y' in config.splitlines():
        spec = importlib.util.spec_from_file_location('minimal_policy', ROOT / 'kernel/validate/minimal-kernel-profile.py')
        policy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(policy)
        policy.check_config(config.decode(), prepare)
    else:
        prepare.check_config(config)
    zimage = args.zimage.read_bytes()
    with tempfile.TemporaryDirectory(prefix='k2-RTC-image-audit-') as temporary:
        flat = Path(temporary) / 'Image'
        subprocess.run(['arm-linux-gnueabihf-objcopy', '-O', 'binary', '-R', '.comment', '-S',
                        str(args.vmlinux), str(flat)], check=True)
        expected = flat.read_bytes()
        matched = False
        for match in re.finditer(b'\x1f\x8b\x08', zimage):
            try:
                if zlib.decompress(zimage[match.start():], 16 + zlib.MAX_WBITS) == expected:
                    matched = True
            except zlib.error:
                pass
        if not matched:
            raise ValueError('Compiled RTC probe ELF does not match the candidate zImage')
    symbols, functions, entry, segments, ranges = kernel_layout(args, data)
    results = {}
    for case in ('success', 'success-with-bus-clock', 'success-other-board', 'IRQ-error', 'registration-error'):
        results[case] = audit_probe_case(case, data, segments, ranges, functions, entry)
    conversions = audit_time_conversion(data, segments, ranges, symbols, functions)
    result = {'time_conversion': conversions, 'cases': results, 'vmlinux_sha256': digest(data), 'zImage_sha256': digest(zimage),
              'audit_script_sha256': digest(Path(__file__).read_bytes()),
              'ELF_matches_candidate_zImage': True, 'reviewed_sources': SOURCES,
              'RTC_NVMEM_implementation_absent': True,
              'reviewed_clock_register_offsets': ['0x0', '0x8', '0xc', '0x60', '0x160'],
              'clock_framework_fully_emulated': False, 'core_registration_fully_emulated': False,
              'scope': 'Actual compiled RTC probe with modeled allocation, IRQ, barriers, clocks, CCU and registration. '
                       'Clock-framework effects and full hardware behavior are not emulated. '
                       'The pinned clock-driver source requires separate register review.'}
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    print('Compiled RTC probe passed five modeled paths and ' +
          str(len(conversions['cases'])) + ' time/alarm conversion cases; GP storage preserved.')


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vmlinux', type=Path, required=True)
    parser.add_argument('--zimage', type=Path, required=True)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    audit(parser.parse_args())
