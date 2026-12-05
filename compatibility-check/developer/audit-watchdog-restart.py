#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Compare compiled stock/candidate watchdog restart writes in synthetic memory."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
from unicorn import UC_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP

ROOT=Path(__file__).resolve().parents[2]
RAM=0x52000000
WDT=0x020500a0
STOCK_SEGMENT_SHA256='94b58226665d98a61070f3fe14855b91e52b8b7a92becff743423cf28ac49ecd'


def load_model():
    spec=importlib.util.spec_from_file_location('pwm_model',ROOT/'compatibility-check/developer/audit-pwm-controller.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.KernelModel


def check_stock(path):
    data=path.read_bytes();offset=struct.unpack_from('<I',data,28)[0];size,count=struct.unpack_from('<HH',data,42)
    loads=[struct.unpack_from('<8I',data,offset+i*size) for i in range(count)]
    loads=[s for s in loads if s[0]==1 and s[4]]
    if len(loads)!=1 or hashlib.sha256(data[loads[0][1]:loads[0][1]+loads[0][4]]).hexdigest()!=STOCK_SEGMENT_SHA256:
        raise ValueError('Expected the pinned official stock kernel ELF segment')


def model_type(base):
    class Model(base):
        drivers={'sunxi_wdt_restart'}
        def memory(self,u,access,address,length,value,opaque):
            if access==UC_MEM_WRITE:self.write(u,access,address,length,value,opaque)
        def write(self,u,access,address,length,value,opaque):
            if WDT<=address<WDT+32:
                if access!=UC_MEM_WRITE or length!=4 or address-WDT not in (0x10,0x14,0x18):
                    raise ValueError('Unexpected watchdog register write')
                self.trace.append((address-WDT,value))
            elif not RAM<=address<=RAM+0x20000-length:
                raise ValueError('Restart wrote outside synthetic watchdog registers/stack')
        def code(self,u,address,length,opaque):
            if address==RAM+0x1d000:
                self.delays+=1
                if self.delays==30:u.emu_stop()
                else:u.reg_write(UC_ARM_REG_PC,u.reg_read(UC_ARM_REG_LR))
                return
            names=self.functions.get(address,set())
            if not names or names&self.drivers:return
            if 'arm_heavy_mb' not in names:
                raise ValueError('Unexpected restart service: '+','.join(sorted(names)))
            u.reg_write(UC_ARM_REG_PC,u.reg_read(UC_ARM_REG_LR))
    return Model


def audit(stock,candidate,stock_wait=False):
    check_stock(stock)
    spec=importlib.util.spec_from_file_location('wdt_prepare',ROOT/'compatibility-check/support/prepare-diagnostic.py')
    prepare=importlib.util.module_from_spec(spec);spec.loader.exec_module(prepare)
    compiled_probe=b'CONFIG_K2_STOCK_WATCHDOG_WAIT=y' in prepare.embedded_config(candidate.read_bytes()).splitlines()
    if compiled_probe!=stock_wait:raise ValueError('Watchdog audit mode differs from the compiled probe configuration')
    base=load_model()
    Model = model_type(base)
    cases=[]
    for cfg in (0,1,2,3,0x400,0xfffc):
        for mode in (0,1,0x10,0xb1,0xfffe):
            rows={}
            for label,path,variant in [('stock',stock,'sun6i_wdt_reg'),('candidate',candidate,'sun20i_wdt_reg')]:
                m=Model(path);u=m.u;m.trace=[];m.delays=0
                u.mem_map(0x02050000,4096)
                start=m.symbols['sunxi_wdt_restart']
                instructions=struct.unpack('<4I',u.mem_read(start,16))
                masks=[0x05903000,0x05934000,0x05935000]
                if [w&0x0ffff000 for w in instructions[1:]]!=masks:
                    raise ValueError('Unreviewed ARM watchdog layout; inspect the compiled function')
                driver_data,regs_offset,base_offset=[w&0xfff for w in instructions[1:]]
                expected_regs=b'\x10\x14\x18\x04\x03\x01'
                if bytes(u.mem_read(m.symbols[variant],6))!=expected_regs:
                    raise ValueError('Unreviewed watchdog register table')
                if label=='candidate' and struct.unpack('<I',u.mem_read(m.symbols[variant]+8,4))[0]!=0x16aa0000:
                    raise ValueError('Unexpected candidate watchdog write key')
                private=RAM+0x8000
                u.mem_write(RAM+driver_data,struct.pack('<I',private))
                u.mem_write(private+regs_offset,struct.pack('<I',m.symbols[variant]))
                u.mem_write(private+base_offset,struct.pack('<I',WDT))
                u.mem_write(m.symbols['arm_delay_ops']+4,struct.pack('<I',RAM+0x1d000))
                u.mem_write(WDT+0x14,struct.pack('<II',cfg,mode))
                u.reg_write(UC_ARM_REG_R0,RAM);u.reg_write(UC_ARM_REG_SP,RAM+0x1f000)
                u.reg_write(UC_ARM_REG_LR,RAM+0x1fff0)
                u.emu_start(start,RAM+0x1fff0,count=200000)
                expected=[(0x14,(cfg&~3)|0x16aa0001),(0x18,(mode&~0xf0)|0x16aa0001),(0x10,0x14af)]
                if m.delays!=30 or m.trace[:3]!=expected:
                    raise ValueError('Compiled restart did not emit the expected reset sequence')
                if (label=='stock' or stock_wait) and len(m.trace)!=3:raise ValueError('Single-program wait loop changed')
                if label=='candidate' and not stock_wait and (len(m.trace)<=3 or any(x!=expected[1] for x in m.trace[3:])):
                    raise ValueError('Candidate repeated-mode loop changed')
                rows[label]={'initial_writes':m.trace[:3],'additional_mode_writes':len(m.trace)-3}
            cases.append({'initial_cfg':cfg,'initial_mode':mode,'traces':rows})
    return {'schema':1,'cases_passed':len(cases),'initial_programming_matches':True,
            'difference':'Candidate matches the stock single-program wait.' if stock_wait else 'Mainline reasserts the mode register while waiting; stock waits without further writes.',
            'stock_wait_probe':stock_wait,
            'interpretation':'A trace difference, not an established cause or proof that either routine resets this board.',
            'scope':'Actual ARM restart instructions; synthetic registers, modeled barriers/delays, no clocks/reset hardware or full kernel shutdown.',
            'stock_segment_sha256':STOCK_SEGMENT_SHA256,
            'candidate_elf_sha256':hashlib.sha256(candidate.read_bytes()).hexdigest(),'cases':cases}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stock-elf',type=Path,required=True);parser.add_argument('--vmlinux',type=Path,required=True)
    parser.add_argument('--stock-wait-probe',action='store_true',help='Require the explicitly compiled stock-style wait probe')
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args();os.umask(0o077)
    result=audit(args.stock_elf,args.vmlinux,args.stock_wait_probe);args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2)+'\n')
    print('Compiled watchdog restart audit passed '+str(result['cases_passed'])+' modeled register cases; hardware restart remains unqualified.')


if __name__=='__main__':main()
