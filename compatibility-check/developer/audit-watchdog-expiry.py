#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Compare the compiled stock and candidate 16-second start sequence in synthetic registers."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
from unicorn import UC_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_R0,UC_ARM_REG_LR,UC_ARM_REG_SP,UC_ARM_REG_PC
ROOT=Path(__file__).resolve().parents[2]
RAM=0x52000000
WDT=0x020500a0


def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m


def audit(stock,candidate):
    prior=module('expiry_restart_model',ROOT/'compatibility-check/developer/audit-watchdog-restart.py');prior.check_stock(stock)
    base=prior.load_model()
    class Model(base):
        drivers={'sunxi_wdt_start','sunxi_wdt_set_timeout','sunxi_wdt_ping'}
        def memory(self,u,access,address,length,value,opaque):
            if access!=UC_MEM_WRITE:return
            if WDT<=address<WDT+32:
                if length!=4 or address-WDT not in (0x10,0x14,0x18):raise ValueError('Unexpected start register write')
                self.trace.append((address-WDT,value))
            elif address==RAM+0x8000+28:
                if length!=4 or value!=16:raise ValueError('Unexpected watchdog timeout update')
            elif not RAM+0x18000<=address<=RAM+0x20000-length:
                raise ValueError('Watchdog start wrote outside reviewed registers/timeout/stack')
        def code(self,u,address,length,opaque):
            names=self.functions.get(address,set())
            if not names or names&self.drivers:return
            if 'arm_heavy_mb' not in names:raise ValueError('Unreviewed watchdog start service: '+','.join(sorted(names)))
            u.reg_write(UC_ARM_REG_PC,u.reg_read(UC_ARM_REG_LR))
    cases=[]
    for cfg in (0,1,2,3,0x400,0xfffc):
        for mode in (0,1,0x10,0xb0,0xfffe):
            rows={}
            for label,path,driver,regs_off,base_off,variant in (
                ('stock',stock,76,100,96,'sun6i_wdt_reg'),
                ('candidate',candidate,88,112,108,'sun20i_wdt_reg')):
                m=Model(path);m.trace=[];u=m.u;u.mem_map(0x02050000,4096)
                words=struct.unpack('<5I',u.mem_read(m.symbols['sunxi_wdt_start'],20))
                if words[1]!=0xe5900000+driver:raise ValueError('Unreviewed watchdog start private-pointer layout')
                private=RAM+0x8000
                u.mem_write(private+driver,struct.pack('<I',private));u.mem_write(private+28,struct.pack('<I',16))
                u.mem_write(private+regs_off,struct.pack('<I',m.symbols[variant]));u.mem_write(private+base_off,struct.pack('<I',WDT))
                if bytes(u.mem_read(m.symbols[variant],6))!=b'\x10\x14\x18\x04\x03\x01':raise ValueError('Unexpected watchdog register table')
                u.mem_write(WDT+0x14,struct.pack('<II',cfg,mode))
                u.reg_write(UC_ARM_REG_R0,private);u.reg_write(UC_ARM_REG_SP,RAM+0x1f000);u.reg_write(UC_ARM_REG_LR,RAM+0x1fff0)
                u.emu_start(m.symbols['sunxi_wdt_start'],RAM+0x1fff0,count=100000)
                value=(mode&~0xf0)|0x16aa00b0
                expected=[(0x18,value),(0x10,0x14af),(0x14,(cfg&~3)|0x16aa0001),(0x18,value|1)]
                if m.trace!=expected or u.reg_read(UC_ARM_REG_R0)!=0:raise ValueError('Watchdog start sequence differs from reviewed stock programming')
                rows[label]=m.trace
            cases.append({'initial_cfg':cfg,'initial_mode':mode,'traces':rows})
    return {'schema':1,'cases_passed':len(cases),'timeout_seconds':16,'initial_programming_matches':True,
            'candidate_elf_sha256':hashlib.sha256(candidate.read_bytes()).hexdigest(),'stock_segment_sha256':prior.STOCK_SEGMENT_SHA256,
            'cases':cases,'scope':'Actual ARM watchdog start/set-timeout instructions; synthetic registers and modeled memory barriers. Does not establish physical countdown, clocks, expiry or reset.'}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--stock-elf',type=Path,required=True);p.add_argument('--vmlinux',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();os.umask(0o077);result=audit(args.stock_elf,args.vmlinux);args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(result,indent=2)+'\n')
    print('Compiled 16-second watchdog start matched stock in 30 synthetic register cases; physical expiry unqualified.')
