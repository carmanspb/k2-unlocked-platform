#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Audit the stock 1.1.8.0 RGB panel command stream in bounded ARM emulation."""
from pathlib import Path
import argparse,os
import struct,json,hashlib
from unicorn import Uc,UC_ARCH_ARM,UC_MODE_ARM,UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC,UC_ARM_REG_LR,UC_ARM_REG_SP,UC_ARM_REG_R0,UC_ARM_REG_R1,UC_ARM_REG_R2
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--stock-elf',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args();os.umask(0o077)
elf=args.stock_elf.read_bytes();u=Uc(UC_ARCH_ARM,UC_MODE_ARM);u.mem_map(0xc0000000,0x3000000)
phoff=struct.unpack_from('<I',elf,28)[0];ents,count=struct.unpack_from('<HH',elf,42)
for i in range(count):
 t,off,addr,_,size,_,_,_=struct.unpack_from('<8I',elf,phoff+i*ents)
 if t==1 and size:
  assert addr==0xc0008000 and hashlib.sha256(elf[off:off+size]).hexdigest()=='94b58226665d98a61070f3fe14855b91e52b8b7a92becff743423cf28ac49ecd', 'Unrecognized stock kernel payload'
  u.mem_write(addr,elf[off:off+size])
u.mem_map(0x30000000,0x100000);u.mem_map(0x31000000,0x1000);u.reg_write(UC_ARM_REG_SP,0x300ff000);u.reg_write(UC_ARM_REG_LR,0x31000000)
frames=[];delays=[];gpio=[];commands=[]
hooks={0xc0158150:'printk',0xc03e3ea8:'gpio-value',0xc03e3ec8:'gpio-direction',0xc03f9114:'delay',0xc03f9230:'command',0xc03f9398:'data',0xc03e3788:'backlight-disable'}
def hook(uc,address,size,data):
 if address==0x31000000:uc.emu_stop();return
 if address in hooks:
  name=hooks[address];args=[uc.reg_read(n) for n in (UC_ARM_REG_R0,UC_ARM_REG_R1,UC_ARM_REG_R2)]
  if name in ('command','data'):
   value=args[0] | (256 if name=='data' else 0);assert value<512;frames.append(value)
   if value<256:commands.append({'bytes':[value],'delay_ms':0})
   else:assert commands and len(commands[-1]['bytes'])<65;commands[-1]['bytes'].append(value&255)
  elif name=='delay':
   assert args[0]<1000;delays.append(args[0])
   if not commands:commands.append({'bytes':[],'delay_ms':0})
   commands[-1]['delay_ms']+=args[0]
  elif name.startswith('gpio'):gpio.append({'operation':name,'args':args})
  uc.reg_write(UC_ARM_REG_R0,0);uc.reg_write(UC_ARM_REG_PC,uc.reg_read(UC_ARM_REG_LR));return
 assert 0xc03f97fc<=address<0xc03fa7c0,hex(address)
u.hook_add(UC_HOOK_CODE,hook);u.emu_start(0xc03f97fc,0x31000004,count=100000)
assert u.reg_read(UC_ARM_REG_PC)==0x31000000 and len(frames)>100
result={'official_firmware':'K2 Plus 1.1.8.0','panel':'gc9503cv_ue_480_800','stock_ELF_sha256':hashlib.sha256(elf).hexdigest(),'frames':frames,'commands':commands,'delays_ms':delays,'GPIO':gpio,'scope':'Executed stock panel-init instructions with GPIO/delay/SPI calls modeled; no hardware access.'}
args.output.mkdir(parents=True,exist_ok=False)
(args.output/'stock-panel-commands.json').write_text(json.dumps(result,indent=2))
lines=['/* Stock K2 Plus 1.1.8.0 GC9503 RGB panel initialization. */','static const struct k2_panel_command k2_stock_gc9503_rgb_commands[] = {']
for c in commands:lines.append('    { '+str(len(c['bytes']))+', '+str(c['delay_ms'])+', { '+(', '.join('0x%02x'%v for v in c['bytes']) or '0')+' } },')
lines.append('};')
(args.output/'stock-panel-fragment.h').write_text('\n'.join(lines)+'\n')
print(json.dumps({'stock_init_frames':len(frames),'commands':len(commands),'delays_ms':delays,'GPIO_setup':gpio,'first_commands':[x['bytes'][:6] for x in commands[:5]],'last_commands':commands[-4:]},indent=2))
