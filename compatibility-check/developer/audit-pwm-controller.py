#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Audit linked K2 Plus PWM callbacks with synthetic registers; never accesses hardware."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
from types import SimpleNamespace

from unicorn import (Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE,
                     UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE)
from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
                               UC_ARM_REG_R3, UC_ARM_REG_PC, UC_ARM_REG_SP,
                               UC_ARM_REG_LR, UC_ARM_REG_C13_C0_3)

ROOT = Path(__file__).resolve().parents[2]
RAM, PWM = 0x52000000, 0x02000c00
STOP = RAM + 0x1fff0
# Pin the current root-guard Kconfig and the reviewed LTS latch-shadow sources.
SOURCES = {'drivers/pinctrl/sunxi/pinctrl-sunxi.h': '78141953e61a5504770932b0de0a129aa7b29845e620f6860b3684a02019468b', 'drivers/clk/sunxi-ng/ccu-sun20i-d1.c': 'af113f318861b53f69aefc033594dbe6d37a676c8896fbc3e37883cfdbbd3d5b',
 'drivers/clk/sunxi-ng/ccu_gate.c': '16c1bdb4d35f929745b6d5caf62f3089d68a37de60483bc2e4692cc14aebbaa0',
 'drivers/clk/sunxi-ng/ccu_reset.c': 'c895dfdaf2a1af2b5aeb28cc43070f40304b51b49f71f35223274e3bf778fef6',
 'drivers/k2/Kconfig': 'a1b0201c853516472c15e5ba3cb869bd48ce62f94fe9a31c792fbf1d8849c7a9',
 'drivers/k2/k2-pwm.c': '5feb1ef13ee64b74c0c33ccc63fcf06e662827448ab22d9673826afaaf6e2085',
 'drivers/pinctrl/sunxi/pinctrl-sun20i-d1.c': '82ad7cc293ccc3ff3dded5b05932575fc57adeafbe783e805fc4b417c6e060a2',
 'drivers/pinctrl/sunxi/pinctrl-sunxi.c': 'e3c1cdde590b73bb6b2adb28ab8df54ecd1c3f94417e84591122d760fd3054c4',
 'include/linux/pwm.h': 'a60a7361942c59bffbe591f2b026d5e6317cb032ec1e0986cfb4abee74af1978',
 'include/linux/reset.h': '40033cc5462d8835edf7e3b8a1f9f4cff61e10d827279ebce589d9143c88811c'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def module(name, directory='developer'):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'compatibility-check' / directory / (name + '.py'))
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class KernelModel:
    """Pinned ARM layouts, actual driver instructions, explicitly modeled services."""
    apis = {'memset', 'mutex_lock', 'mutex_unlock', 'clk_get_rate',
            'mul_u64_u64_div_u64', 'div64_u64', 'arm_heavy_mb',
            'of_machine_compatible_match', 'devm_pwmchip_alloc', '__mutex_init',
            'devm_platform_ioremap_resource', 'devm_clk_get_enabled',
            '__devm_reset_control_get', 'reset_control_status', '__devm_pwmchip_add',
            'dev_err_probe'}
    drivers = {'k2_pwm_request', 'k2_pwm_read', 'k2_pwm_get_state',
               'k2_pwm_apply', 'k2_pwm_probe'}

    def __init__(self, elf):
        data = elf.read_bytes()
        self.symbols, self.functions = {}, {}
        for line in subprocess.check_output(['arm-linux-gnueabihf-nm', '-n', str(elf)], text=True).splitlines():
            fields = line.split()
            if len(fields) != 3:
                continue
            address = int(fields[0], 16)
            self.symbols[fields[2]] = address
            if fields[1] in 'tTwW' and not fields[2].startswith('$'):
                self.functions.setdefault(address, set()).add(fields[2])
        require(self.drivers <= self.symbols.keys(), 'Missing linked PWM functions')
        phoff = struct.unpack_from('<I', data, 28)[0]
        size, count = struct.unpack_from('<HH', data, 42)
        segments = [struct.unpack_from('<8I', data, phoff + i * size) for i in range(count)]
        segments = [segment for segment in segments if segment[0] == 1]
        ranges = []
        for low, high in sorted((s[2] & ~4095, (s[2] + s[5] + 4095) & ~4095) for s in segments):
            if ranges and low <= ranges[-1][1]:
                ranges[-1] = (ranges[-1][0], max(high, ranges[-1][1]))
            else:
                ranges.append((low, high))
        require(sum(high - low for low, high in ranges) <= 128 * 1024 * 1024,
                'Unexpected kernel layout')
        self.u = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        for low, high in ranges:
            self.u.mem_map(low, high - low)
        for _, offset, address, _, filesz, memsz, _, _ in segments:
            require(filesz <= memsz and offset + filesz <= len(data), 'Invalid ELF segment')
            self.u.mem_write(address, data[offset:offset + filesz])
        self.u.mem_map(RAM, 0x20000)
        self.u.mem_map(PWM & ~4095, 4096)
        self.u.reg_write(UC_ARM_REG_C13_C0_3, RAM + 0x4000)
        self.phase, self.fixture = 'channel', {}
        self.calls, self.writes, self.reads = [], [], []
        self.rate = 24000000
        self.u.hook_add(UC_HOOK_CODE, self.code)
        self.u.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.memory)
        self.reset_ram()

    def reset_ram(self):
        self.u.mem_write(RAM, bytes(0x10000))
        # dev.driver_data, private.base and private.mod in the audited ARM ABI.
        self.u.mem_write(RAM + 0x40, struct.pack('<I', RAM + 0x3000))
        self.u.mem_write(RAM + 0x3000, struct.pack('<2I', PWM, RAM + 0x5000))
        self.u.mem_write(RAM + 0x1040, struct.pack('<I', RAM + 0x3000))

    def string(self, pointer):
        return bytes(self.u.mem_read(pointer, 80)).split(b'\0', 1)[0].decode()

    def arg64(self, low, high):
        return self.u.reg_read(low) | (self.u.reg_read(high) << 32)

    def code(self, uc, address, length, opaque):
        names = self.functions.get(address, set())
        if not names or names & self.drivers:
            return
        matched = names & self.apis
        require(bool(matched), 'Unexpected PWM call: ' + ','.join(sorted(names)))
        name = sorted(matched)[0]
        self.calls.append(name)
        if name == 'memset':
            dest, count = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R2)
            require(RAM <= dest and dest + count < RAM + 0x20000, 'Unexpected memset range')
            uc.mem_write(dest, bytes([uc.reg_read(UC_ARM_REG_R1) & 255]) * count)
            value = dest
        elif name in {'mutex_lock', 'mutex_unlock', 'arm_heavy_mb'}:
            value = 0
        elif self.phase == 'probe':
            value = self.probe_service(name)
        elif name == 'clk_get_rate':
            require(uc.reg_read(UC_ARM_REG_R0) == RAM + 0x5000, 'Unexpected PWM module clock')
            value = self.rate
        elif name in {'div64_u64', 'mul_u64_u64_div_u64'}:
            a = self.arg64(UC_ARM_REG_R0, UC_ARM_REG_R1)
            b = self.arg64(UC_ARM_REG_R2, UC_ARM_REG_R3)
            c = struct.unpack('<Q', uc.mem_read(uc.reg_read(UC_ARM_REG_SP), 8))[0] if name.startswith('mul_') else b
            require(c != 0, 'Modeled arithmetic divided by zero')
            value = a * b // c if name.startswith('mul_') else a // c
            require(value < 1 << 64, 'Modeled arithmetic overflow')
        else:
            raise ValueError('Unexpected channel service: ' + name)
        uc.reg_write(UC_ARM_REG_R0, value & 0xffffffff)
        uc.reg_write(UC_ARM_REG_R1, (value & 0xffffffffffffffff) >> 32)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def probe_service(self, name):
        u, f = self.u, self.fixture
        if name == 'of_machine_compatible_match':
            pointer, end = struct.unpack('<2I', u.mem_read(u.reg_read(UC_ARM_REG_R0), 8))
            identity = self.string(pointer)
            require(end == 0 and identity in {'creality,k2plus', 'creality,k2pro'}, 'Unexpected board match')
            return int(identity == f['board'])
        if name == 'devm_pwmchip_alloc':
            require(tuple(u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)) ==
                    (RAM + 0x10, 8, 28), 'Unexpected PWM allocation ABI')
            return -12 if f['case'] == 'alloc-error' else RAM + 0x1000
        if name == '__mutex_init':
            return 0
        if name == 'devm_platform_ioremap_resource':
            require(u.reg_read(UC_ARM_REG_R0) == RAM and u.reg_read(UC_ARM_REG_R1) == 0, 'Unexpected PWM resource')
            return -12 if f['case'] == 'map-error' else PWM
        if name == 'devm_clk_get_enabled':
            clock = self.string(u.reg_read(UC_ARM_REG_R1))
            require(u.reg_read(UC_ARM_REG_R0) == RAM + 0x10 and clock in {'bus', 'mod'}, 'Unexpected probe clock')
            return -2 if f['case'] == clock + '-clock-error' else RAM + 0x5000 + (clock == 'mod') * 256
        if name == '__devm_reset_control_get':
            require(tuple(u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)) ==
                    (RAM + 0x10, 0, 0, 4), 'Unexpected reset flags; implicit deassert forbidden')
            return -517 if f['case'] == 'reset-get-error' else RAM + 0x5200
        if name == 'reset_control_status':
            require(u.reg_read(UC_ARM_REG_R0) == RAM + 0x5200, 'Unexpected reset-status handle')
            return f['status']
        if name == '__devm_pwmchip_add':
            require(u.reg_read(UC_ARM_REG_R0) == RAM + 0x10 and u.reg_read(UC_ARM_REG_R1) == RAM + 0x1000,
                    'Unexpected PWM registration')
            ops = self.symbols['k2_pwm_ops']
            require(struct.pack('<I', ops) in bytes(u.mem_read(RAM + 0x1000, 0x400)), 'PWM ops were not registered')
            expected = [self.symbols['k2_pwm_request']] + [0] * 7 + [self.symbols['k2_pwm_apply'], self.symbols['k2_pwm_get_state']]
            require(list(struct.unpack('<10I', u.mem_read(ops, 40))) == expected, 'Unexpected registered PWM callbacks')
            return -22 if f['case'] == 'registration-error' else 0
        if name == 'dev_err_probe':
            return u.reg_read(UC_ARM_REG_R1)
        raise ValueError('Unexpected probe service: ' + name)

    def memory(self, uc, access, address, length, value, opaque):
        if PWM <= address < PWM + 0x400:
            offset = address - PWM
            require(self.phase == 'channel' and length == 4 and
                    offset in {0x28, 0x40, 0x80, 0x1a0, 0x1a4}, 'Unexpected PWM register access')
            if access == UC_MEM_WRITE:
                self.writes.append((offset, value))
            else:
                self.reads.append(offset)
        elif PWM & ~4095 <= address < (PWM & ~4095) + 4096:
            raise ValueError('Access outside the declared PWM register window')
        elif access == UC_MEM_WRITE:
            require(RAM <= address and address + length <= RAM + 0x20000, 'Write outside synthetic RAM/PWM')

    def run(self, operation, expected, channel=5, state=None):
        self.calls.clear()
        self.writes.clear()
        self.reads.clear()
        self.u.mem_write(RAM + 0x1008, struct.pack('<I', channel))
        if state is not None:
            self.u.mem_write(RAM + 0x2000, struct.pack('<QQIB3x', *state))
        for register, value in ((UC_ARM_REG_R0, RAM), (UC_ARM_REG_R1, RAM + 0x1000),
                                (UC_ARM_REG_R2, RAM + 0x2000), (UC_ARM_REG_SP, RAM + 0x1f000),
                                (UC_ARM_REG_LR, STOP)):
            self.u.reg_write(register, value)
        self.u.emu_start(self.symbols['k2_pwm_' + operation], STOP, count=100000)
        require(self.u.reg_read(UC_ARM_REG_PC) == STOP and
                self.u.reg_read(UC_ARM_REG_R0) == expected & 0xffffffff, 'Unexpected PWM return: ' + operation)


def channel_denials(model):
    result = []
    model.phase = 'denial'
    for channel in range(8):
        for operation in ('request', 'get_state', 'apply'):
            if channel == 5 and operation != 'request':
                continue
            for enabled in ((0, 1) if operation == 'apply' else (0,)):
                model.run(operation, 0 if channel == 5 else -1, channel, (100000, 50000, 1, enabled))
                require(not model.reads and not model.writes, 'Denied channel accessed PWM registers')
                result.append({'channel': channel, 'operation': operation, 'enabled': enabled})
    return result


def channel_five_scenarios():
    # name, operation, running, period, duty, polarity, pair, rate, errno
    return [
        ('read-active', 'get_state', True, 100000, 50000, 1, 0, 24000000, 0),
        ('read-inactive', 'get_state', False, 100000, 50000, 1, 0, 24000000, 0),
        ('read-unsupported-parent', 'get_state', True, 100000, 50000, 1, 128, 24000000, -95),
        ('read-zero-clock', 'get_state', True, 100000, 50000, 1, 0, 0, -95),
        ('apply-unsupported-parent', 'apply', False, 100000, 50000, 1, 128, 24000000, -95),
        ('apply-zero-clock', 'apply', False, 100000, 50000, 1, 0, 0, -95),
        ('update-duty', 'apply', True, 100000, 75000, 1, 0, 24000000, 0),
        ('refuse-period-change', 'apply', True, 100001, 50000, 1, 0, 24000000, -16),
        ('refuse-polarity-change', 'apply', True, 100000, 50000, 0, 0, 24000000, -16),
        ('refuse-zero-period', 'apply', True, 0, 0, 1, 0, 24000000, -22),
        ('refuse-duty-over-period', 'apply', True, 100000, 100001, 1, 0, 24000000, -22),
        ('enable-inactive', 'apply', False, 100000, 50000, 1, 0, 24000000, 0),
        ('enable-long-period', 'apply', False, 10000000, 5000000, 1, 0, 24000000, 0),
        ('refuse-unrepresentable-period', 'apply', False, 10**12, 0, 1, 0, 24000000, -34),
        ('disable-active', 'apply', True, 100000, 50000, 1, 0, 24000000, 0),
        ('disable-inactive', 'apply', False, 100000, 50000, 1, 0, 24000000, 0)]


def channel_five(model):
    scenarios = channel_five_scenarios()
    results = []
    model.phase = 'channel'
    for name, operation, active, period, duty, polarity, pair, rate, expected in scenarios:
        before = bytearray(bytes([0x5a, 0xc3, 0x69, 0x96]) * 256)
        gate = 0xa5a5a5a5 if active else 0xa5a5a585
        for offset, value in ((0x28, pair), (0x40, gate), (0x80, gate),
                              (0x1a0, 0x5a5a0000), (0x1a4, (2399 << 16) | 1200)):
            struct.pack_into('<I', before, offset, value)
        model.u.mem_write(PWM, bytes(before))
        model.rate = rate
        model.run(operation, expected, state=(period, duty, polarity, int(not name.startswith('disable-'))))
        after = bytes(model.u.mem_read(PWM, 0x400))
        allowed = {0x1a0, 0x1a4, 0x40, 0x80} if operation == 'apply' and not expected else set()
        for offset in range(0, 0x400, 4):
            old, new = struct.unpack_from('<I', before, offset)[0], struct.unpack_from('<I', after, offset)[0]
            require(offset in allowed or old == new, 'Sibling channel or pair register changed: ' + name)
            if offset in {0x40, 0x80}:
                require((old ^ new) & ~(1 << 5) == 0, 'Shared gate/enable changed another channel')
        if expected or operation == 'get_state':
            require(not model.writes, 'Failed/read operation wrote PWM registers')
        elif name.startswith('disable-'):
            require(model.writes == [(0x80, 0xa5a5a585), (0x40, 0xa5a5a585)], 'Unexpected disable writes')
        else:
            packed = (59999 << 16) | 30000 if name == 'enable-long-period' else (2399 << 16) | (1800 if name == 'update-duty' else 1200)
            writes = [] if active else [(0x1a0, 0x5a5a0003 if name == 'enable-long-period' else 0x5a5a0000)]
            writes += [(0x1a4, packed), (0x40, 0xa5a5a5a5), (0x80, 0xa5a5a5a5)]
            require(model.writes == writes, 'Unexpected enabled-channel writes: ' + name)
        if operation == 'get_state' and not expected:
            require(struct.unpack('<QQIB', model.u.mem_read(RAM + 0x2000, 21)) ==
                    (100000, 50000, 1, int(active)), 'Unexpected decoded PWM state')
        results.append({'case': name, 'MMIO_writes': model.writes.copy(), 'other_channels_preserved': True})
    return results


def probe_paths(model):
    scenarios = [('success', 'creality,k2plus', 0, 0),
                 ('reset-asserted', 'creality,k2plus', 1, -16),
                 ('reset-status-unsupported', 'creality,k2plus', -95, -95),
                 ('Pro-refused', 'creality,k2pro', 0, -19),
                 ('other-board-refused', 'other,board', 0, -19),
                 ('alloc-error', 'creality,k2plus', 0, -12),
                 ('map-error', 'creality,k2plus', 0, -12),
                 ('bus-clock-error', 'creality,k2plus', 0, -2),
                 ('mod-clock-error', 'creality,k2plus', 0, -2),
                 ('reset-get-error', 'creality,k2plus', 0, -517),
                 ('registration-error', 'creality,k2plus', 0, -22)]
    results = []
    model.phase = 'probe'
    for case, board, status, expected in scenarios:
        model.reset_ram()
        model.fixture = {'case': case, 'board': board, 'status': status}
        model.run('probe', expected)
        require(('__devm_pwmchip_add' in model.calls) == (case in {'success', 'registration-error'}), 'Unexpected registration path')
        require(('reset_control_status' in model.calls) == (case in {'success', 'reset-asserted', 'reset-status-unsupported', 'registration-error'}), 'Unexpected reset-status path')
        require(not model.reads and not model.writes, 'Probe accessed PWM registers')
        results.append({'case': case, 'modeled_calls': model.calls.copy(), 'no_PWM_MMIO_access': True})
    return results


def audit(args):
    require(not args.output.exists(), 'Use a fresh audit output path')
    for name, expected in SOURCES.items():
        require(digest((args.source / name).read_bytes()) == expected, 'Unreviewed PWM/framework source: ' + name)
    prepare = module('prepare-diagnostic', 'support')
    manifest = json.loads((args.image / 'manifest.json').read_text())
    require(manifest['model'] == 'k2-plus', 'PWM audit requires K2 Plus')
    config = prepare.checked_file(args.image, manifest, 'kernel.config')
    require(prepare.check_config(config), 'PWM audit requires restricted controller mode')
    require(b'CONFIG_THUMB2_KERNEL=y' not in config.splitlines(), 'This audit requires ARM mode')
    prepare.check_tree(prepare.checked_file(args.image, manifest, 'k2-plus.dtb'), 'k2-plus', pwm_backlight_only=True)
    zimage = prepare.checked_file(args.image, manifest, 'zImage')
    require(prepare.embedded_config(zimage) == config, 'Packaged configuration mismatch')
    with tempfile.TemporaryDirectory(prefix='k2-PWM-audit-') as temporary:
        rtc_path = Path(temporary) / 'rtc.json'
        module('audit-rtc-probe').audit(SimpleNamespace(vmlinux=args.vmlinux, zimage=args.image / 'zImage',
                                                       source=args.source, output=rtc_path))
        rtc = json.loads(rtc_path.read_text())
    model = KernelModel(args.vmlinux)
    denied = channel_denials(model)
    allowed = channel_five(model)
    probes = probe_paths(model)
    result = {'denied_channel_cases': denied, 'channel_5_cases': allowed, 'probe_cases': probes,
              'case_counts': [len(denied), len(allowed), len(probes)],
              'vmlinux_sha256': rtc['vmlinux_sha256'], 'zImage_sha256': digest(zimage),
              'audit_script_sha256': digest(Path(__file__).read_bytes()), 'reviewed_sources': SOURCES,
              'ELF_matches_packaged_zImage': rtc['ELF_matches_candidate_zImage'],
              'RTC_recovery_storage_audit': rtc, 'hardware_qualification': False,
              'scope': 'Actual linked ARM PWM functions with synthetic registers and pinned ABI. '
                       'Clock rates/enabling, reset status, registration, allocation, locks, barriers, '
                       'memset and 64-bit math are modeled. Full clock/reset/pinctrl framework effects, '
                       'concurrency and physical hardware are not emulated.'}
    with args.output.open('x') as stream:
        json.dump(result, stream, indent=2)
        stream.write('\n')
    print('Linked PWM audit passed 29 denied-channel, 16 channel-5 and 11 probe cases; RTC safeguards passed.')


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vmlinux', type=Path, required=True)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    audit(parser.parse_args())
