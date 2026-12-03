#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check compiled watchdog probe priority against the PSCI notifier; never calls firmware."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
from unicorn import UC_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_R0,UC_ARM_REG_R1,UC_ARM_REG_LR,UC_ARM_REG_SP,UC_ARM_REG_PC
ROOT=Path(__file__).resolve().parents[2]
RAM=0x52000000


def audit(path,expected):
    spec=importlib.util.spec_from_file_location('priority_model',ROOT/'compatibility-check/developer/audit-pwm-controller.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    class Model(module.KernelModel):
        drivers={'sunxi_wdt_probe'}
        def memory(self,u,access,address,length,value,opaque):
            if access==UC_MEM_WRITE and not RAM<=address<=RAM+0x20000-length:raise ValueError('Probe wrote outside synthetic platform/private/stack memory')
        def code(self,u,address,length,opaque):
            names=self.functions.get(address,set())
            if not names or names&self.drivers:return
            if 'watchdog_set_restart_priority' in names:
                self.priority=u.reg_read(UC_ARM_REG_R1);self.wdd=u.reg_read(UC_ARM_REG_R0);u.emu_stop();return
            if names&{'devm_kmalloc','devm_kmalloc_noprof','devm_kzalloc'}:value=RAM+0x8000
            elif 'of_device_get_match_data' in names:value=self.symbols['sun20i_wdt_reg']
            elif 'devm_platform_ioremap_resource' in names:value=0x020500a0
            elif 'watchdog_init_timeout' in names:value=0
            else:raise ValueError('Unexpected pre-registration service: '+','.join(sorted(names)))
            u.reg_write(UC_ARM_REG_R0,value);u.reg_write(UC_ARM_REG_PC,u.reg_read(UC_ARM_REG_LR))
    m=Model(path);m.priority=None
    psci=m.symbols['psci_sys_reset_nb'];callback,_,firmware_priority=struct.unpack('<IIi',m.u.mem_read(psci,12))
    if callback!=m.symbols['psci_sys_reset'] or firmware_priority!=129:raise ValueError('Unreviewed PSCI notifier layout/priority')
    m.u.reg_write(UC_ARM_REG_R0,RAM);m.u.reg_write(UC_ARM_REG_SP,RAM+0x1f000);m.u.reg_write(UC_ARM_REG_LR,RAM+0x1fff0)
    m.u.emu_start(m.symbols['sunxi_wdt_probe'],RAM+0x1fff0,count=100000)
    if m.priority!=expected or m.wdd!=RAM+0x8000:raise ValueError('Compiled watchdog priority differs from expected selection')
    # Execute the actual setter after observing its call, with no hardware or notifier invocation.
    setter=m.symbols['watchdog_set_restart_priority'];m.drivers.add('watchdog_set_restart_priority')
    instructions=struct.unpack('<2I',m.u.mem_read(setter,8))
    if instructions[0]&0xfffff000!=0xe5801000:raise ValueError('Unreviewed watchdog priority setter')
    offset=instructions[0]&0xfff
    m.u.reg_write(UC_ARM_REG_LR,RAM+0x1fff0);m.u.emu_start(setter,RAM+0x1fff0,count=1000)
    if struct.unpack('<i',m.u.mem_read(m.wdd+offset,4))[0]!=expected:raise ValueError('Priority setter did not store expected value')
    return {'schema':1,'watchdog_priority':m.priority,'PSCI_priority':firmware_priority,'watchdog_before_PSCI':m.priority>firmware_priority,
            'candidate_elf_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
            'scope':'Actual ARM watchdog probe through priority selection and actual priority setter; static compiled PSCI notifier. Allocation/device services modeled. No firmware, restart callbacks or hardware executed.'}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--vmlinux',type=Path,required=True);p.add_argument('--expected',type=int,choices=(128,255),required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();os.umask(0o077);result=audit(args.vmlinux,args.expected);args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))
