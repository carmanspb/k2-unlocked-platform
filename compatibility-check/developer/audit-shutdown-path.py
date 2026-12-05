#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Trace compiled normal reboot dispatch with modeled blocking services, never hardware."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
from unicorn import UC_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_R0,UC_ARM_REG_R1,UC_ARM_REG_R2,UC_ARM_REG_PC,UC_ARM_REG_LR,UC_ARM_REG_SP
ROOT=Path(__file__).resolve().parents[2]
RAM=0x52000000
EXPECTED=['reboot-notifiers','disable-usermode-helpers','device-shutdown','restart-prepare-notifiers',
          'migrate-to-reboot-cpu','syscore-shutdown','restart-message','kmsg-dump','stop-secondary-cpus','restart-chain']
EMERGENCY=['kmsg-dump','emergency-console-mode','console-flush','stop-secondary-cpus','restart-chain']


def model_type(base):
    class Model(base):
        drivers={'kernel_restart','kernel_restart_prepare','machine_restart','emergency_restart','sysrq_handle_reboot'}
        def memory(self,u,access,address,length,value,opaque):
            if access!=UC_MEM_WRITE:return
            if address==self.symbols['system_state'] and length==4:
                if value!=6:raise ValueError('Unexpected SYSTEM_RESTART value')
                self.state_write=True
            elif not RAM<=address<=RAM+0x20000-length:
                raise ValueError('Reboot dispatch wrote outside modeled stack/system state')
        def code(self,u,address,length,opaque):
            names=self.functions.get(address,set())
            if not names or names&self.drivers:return
            if 'do_kernel_restart' in names:stage='restart-chain'
            elif 'blocking_notifier_call_chain' in names:
                head=u.reg_read(UC_ARM_REG_R0);action=u.reg_read(UC_ARM_REG_R1)
                if head==self.symbols['reboot_notifier_list'] and action==1:stage='reboot-notifiers'
                elif head==self.symbols['restart_prep_handler_list'] and action==0:stage='restart-prepare-notifiers'
                else:raise ValueError('Unexpected reboot notifier head/action')
            else:
                mapping={'__usermodehelper_disable':'disable-usermode-helpers','device_shutdown':'device-shutdown',
                         'migrate_to_reboot_cpu':'migrate-to-reboot-cpu','syscore_shutdown':'syscore-shutdown',
                         '_printk':'restart-message','kmsg_dump_desc':'kmsg-dump','smp_send_stop':'stop-secondary-cpus',
                         'nbcon_cpu_emergency_enter':'emergency-console-mode','printk_trigger_flush':'console-flush'}
                found=names&mapping.keys()
                if len(found)!=1:raise ValueError('Unexpected reboot service: '+','.join(sorted(names)))
                stage=mapping[found.pop()]
            self.stages.append(stage)
            if stage=='kmsg-dump' and u.reg_read(UC_ARM_REG_R0)!=self.dump_reason:raise ValueError('Unexpected shutdown dump reason')
            if stage==self.stall or stage=='restart-chain':u.emu_stop();return
            u.reg_write(UC_ARM_REG_R0,0);u.reg_write(UC_ARM_REG_PC,u.reg_read(UC_ARM_REG_LR))
    return Model


def audit(path):
    spec=importlib.util.spec_from_file_location('shutdown_model',ROOT/'compatibility-check/developer/audit-pwm-controller.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    Model = model_type(module.KernelModel)
    cases=[]
    for command in (False,True):
        for stall in (None,*EXPECTED[:-1]):
            m=Model(path);m.stages=[];m.state_write=False;m.stall=stall;m.dump_reason=4
            m.u.mem_write(RAM+0x18000,b'synthetic-reboot\0')
            m.u.reg_write(UC_ARM_REG_R0,RAM+0x18000 if command else 0)
            m.u.reg_write(UC_ARM_REG_SP,RAM+0x1f000);m.u.reg_write(UC_ARM_REG_LR,RAM+0x1fff0)
            m.u.emu_start(m.symbols['kernel_restart'],RAM+0x1fff0,count=100000)
            expected=EXPECTED if stall is None else EXPECTED[:EXPECTED.index(stall)+1]
            if m.stages!=expected:raise ValueError('Compiled shutdown call order changed')
            if stall is None and not m.state_write:raise ValueError('SYSTEM_RESTART was not set')
            cases.append({'command_present':command,'modeled_stall':stall,'stages_reached':m.stages,
                          'restart_chain_reached':m.stages[-1]=='restart-chain'})
    emergency=[]
    available=Model(path).symbols
    for entry in ('emergency_restart','sysrq_handle_reboot'):
        if entry not in available:
            continue
        order=EMERGENCY
        for stall in (None,*order[:-1]):
            m=Model(path);m.stages=[];m.state_write=False;m.stall=stall;m.dump_reason=3
            m.u.reg_write(UC_ARM_REG_R0,ord('b') if entry=='sysrq_handle_reboot' else 0)
            m.u.reg_write(UC_ARM_REG_SP,RAM+0x1f000);m.u.reg_write(UC_ARM_REG_LR,RAM+0x1fff0)
            m.u.emu_start(m.symbols[entry],RAM+0x1fff0,count=100000)
            expected=order if stall is None else order[:order.index(stall)+1]
            if m.stages!=expected:raise ValueError('Compiled emergency path did not bypass shutdown callbacks')
            if stall is None and not m.state_write:raise ValueError('Emergency path did not set SYSTEM_RESTART')
            emergency.append({'entry':entry,'modeled_stall':stall,'stages_reached':m.stages})
    return {'schema':1,'cases_passed':len(cases),'order':EXPECTED,'cases':cases,
            'emergency_cases_passed':len(emergency),'emergency_cases':emergency,
            'candidate_elf_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
            'scope':'Actual ARM reboot dispatch instructions; notifier bodies, drivers, CPU stopping, logging and syscore callbacks are modeled. Stops at restart-chain entry; no clocks/reset hardware.',
            'interpretation':'A saved intent marker before reboot does not establish that device shutdown or the restart handler was reached. Modeled stalls identify observation boundaries, not the actual failing device.'}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--vmlinux',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);args=parser.parse_args();os.umask(0o077)
    result=audit(args.vmlinux);args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2)+'\n')
    print('Compiled shutdown dispatch passed '+str(result['cases_passed'])+' normal and '+str(result['emergency_cases_passed'])+' emergency modeled cases; live stall location remains unknown.')
