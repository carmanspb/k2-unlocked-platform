#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check linked watchdog takeover with synthetic registers; never accesses hardware."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
from unicorn import UC_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC

ROOT = Path(__file__).resolve().parents[2]
RAM, WDT = 0x52000000, 0x020500a0
# Source/layout pins are set after reviewing the LTS takeover and worker changes.
SOURCES = {'drivers/watchdog/sunxi_wdt.c': '93464e800eb849776058bbe92076dcaf6b0dbcbc6804ad64bb76d400fbf9326b', 'drivers/watchdog/watchdog_dev.c': '07e4291f639506d558d9eaf0176f7b901ab132580f1800c58dc2340c70814bf2', 'include/linux/watchdog.h': 'd7d413c8c85a086f231affe27d03ba3d9981d5ddc5ad735ebace7f66c5ba10b2'}
TIMEOUTS = {0: 1, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 8, 8: 10, 9: 12, 10: 14, 11: 16}
INTERVALS = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 8: 7, 10: 8, 12: 9, 14: 10, 16: 11}


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def model_type(base):
    class Model(base):
        drivers = {'sunxi_wdt_probe', 'sunxi_wdt_start', 'sunxi_wdt_set_timeout',
                   'sunxi_wdt_ping', 'watchdog_set_restart_priority', '_set_bit'}

        def memory(self, u, access, address, length, value, opaque):
            if WDT <= address < WDT + 32:
                if length != 4 or address-WDT not in (0x10, 0x14, 0x18):
                    raise ValueError('Unexpected watchdog register access')
                if access == UC_MEM_WRITE:
                    self.trace.append((address-WDT, value))
            elif access == UC_MEM_WRITE and not RAM <= address <= RAM+0x20000-length:
                raise ValueError('Probe wrote outside modeled watchdog/stack')

        def code(self, u, address, length, opaque):
            names = self.functions.get(address, set())
            if not names or names & self.drivers:
                return
            if names & {'devm_kmalloc', 'devm_kmalloc_noprof'}:
                if u.reg_read(UC_ARM_REG_R1) != 0x74:
                    raise ValueError('Watchdog private structure layout changed')
                value = RAM+0x8000
            elif 'of_device_get_match_data' in names:
                value = self.symbols['sun20i_wdt_reg']
            elif 'devm_platform_ioremap_resource' in names:
                value = WDT
            elif names & {'watchdog_init_timeout', 'arm_heavy_mb'}:
                value = 0
            elif 'devm_watchdog_register_device' in names:
                self.registered = u.reg_read(UC_ARM_REG_R1)
                u.emu_stop()
                return
            else:
                raise ValueError('Unexpected takeover service: ' + ','.join(sorted(names)))
            u.reg_write(UC_ARM_REG_R0, value)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    return Model


def check_takeover_cases(Model, args, base, expected_priority):
    m = Model(args.vmlinux)
    m.u.mem_map(WDT & ~4095, 4096)
    results = []
    for enabled in (0, 1):
        for interval in range(16):
            m.reset_ram(); m.trace = []; m.registered = None
            mode = 0x400 | (interval << 4) | enabled
            cfg = 0xfffc
            m.u.mem_write(WDT+0x14, struct.pack('<II', cfg, mode))
            for reg, value in ((UC_ARM_REG_R0, RAM), (UC_ARM_REG_SP, RAM+0x1f000),
                               (UC_ARM_REG_LR, base.STOP)):
                m.u.reg_write(reg, value)
            m.u.emu_start(m.symbols['sunxi_wdt_probe'], base.STOP, count=100000)
            if m.registered != RAM+0x8000:
                raise ValueError('Probe did not reach device registration')
            timeout = struct.unpack('<I', m.u.mem_read(m.registered+0x1c, 4))[0]
            status = struct.unpack('<I', m.u.mem_read(m.registered+0x60, 4))[0]
            priority = struct.unpack('<I', m.u.mem_read(m.registered+0x48, 4))[0]
            expected_timeout = TIMEOUTS.get(interval, 16) if enabled else 16
            expected_mode = (mode & ~0xf0) | (INTERVALS[expected_timeout] << 4) | 0x16aa0000
            expected = [(0x18, expected_mode), (0x10, 0x14af),
                        (0x14, cfg | 0x16aa0001), (0x18, expected_mode | 1)] if enabled else []
            if (timeout != expected_timeout or bool(status & (1 << 3)) != bool(enabled) or
                    not status & (1 << 2) or priority != expected_priority or m.trace != expected):
                raise ValueError('Watchdog takeover state/register trace differs from reviewed policy')
            results.append({'running': bool(enabled), 'interval_encoding': interval,
                            'timeout_seconds': timeout, 'writes': m.trace})
    return results


def audit(args):
    if args.output.exists():
        raise ValueError('Use a fresh audit output')
    for name, expected in SOURCES.items():
        if hashlib.sha256((args.source / name).read_bytes()).hexdigest() != expected:
            raise ValueError('Unreviewed watchdog source: ' + name)
    prepare = module('boot_prepare', 'compatibility-check/support/prepare-diagnostic.py')
    config = prepare.embedded_config(args.vmlinux.read_bytes()).splitlines()
    if b'CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y' not in config or b'CONFIG_WATCHDOG_OPEN_TIMEOUT=0' not in config:
        raise ValueError('Boot watchdog worker must remain enabled without a userspace-open deadline')
    expected_priority = 255 if b'CONFIG_K2_WATCHDOG_FIRST=y' in config else 128
    base = module('boot_model', 'compatibility-check/developer/audit-pwm-controller.py')

    Model = model_type(base.KernelModel)

    results = check_takeover_cases(Model, args, base, expected_priority)
    result = {'schema': 1, 'cases_passed': len(results), 'cases': results,
              'source_pins': SOURCES, 'vmlinux_sha256': hashlib.sha256(args.vmlinux.read_bytes()).hexdigest(),
              'boot_worker_enabled': True, 'userspace_open_timeout_seconds': 0,
              'scope': 'Actual ARM probe/start/timeout instructions with synthetic watchdog registers. '
                       'Allocation, match data, timeout initialization, barriers and registration are modeled. '
                       'Worker timing and physical reset are not executed or qualified.'}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2)+'\n')
    print('Compiled watchdog takeover passed 32 running/stopped interval cases; no hardware accessed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--vmlinux', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    audit(parser.parse_args())
