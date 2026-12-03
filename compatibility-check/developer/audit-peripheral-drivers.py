#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Audit linked peripheral GPIO safeguards and stock-matched panel frames; no hardware access."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
from unicorn import UC_MEM_WRITE
from unicorn.arm_const import *

root = Path(__file__).resolve().parents[2]
# Reviewed 6.18.66 pinctrl layout: dat_shadow precedes pow_mod_sel_offset.
PINCTRL_SOURCES = {'drivers/pinctrl/sunxi/pinctrl-sunxi.c': 'e3c1cdde590b73bb6b2adb28ab8df54ecd1c3f94417e84591122d760fd3054c4', 'drivers/pinctrl/sunxi/pinctrl-sunxi.h': '78141953e61a5504770932b0de0a129aa7b29845e620f6860b3684a02019468b'}

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--source', type=Path, required=True)
parser.add_argument('--vmlinux', type=Path, required=True)
parser.add_argument('--image', type=Path, required=True)
parser.add_argument('--stock-panel-audit', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
os.umask(0o077)
for name, expected in PINCTRL_SOURCES.items():
    if hashlib.sha256((args.source / name).read_bytes()).hexdigest() != expected:
        raise ValueError('Unreviewed peripheral pinctrl source: ' + name)
s = importlib.util.spec_from_file_location('pwm', root / 'compatibility-check/developer/audit-pwm-controller.py')
p = importlib.util.module_from_spec(s)
s.loader.exec_module(p)
RAM, PIO = p.RAM, 0x2000000

class BiasModel(p.KernelModel):
 drivers={'sunxi_pmx_request'}
 def code(self,u,addr,length,unused):
  names=self.functions.get(addr,set())
  if not names or names&self.drivers:return
  choices={'pinctrl_dev_get_drvdata','memset','__memset','snprintf','regulator_get','regulator_enable','regulator_get_voltage','of_machine_compatible_match','_raw_spin_lock_irqsave','_raw_spin_unlock_irqrestore','arm_heavy_mb'}
  match=names&choices;assert match,(hex(addr),names)
  name=sorted(match)[0];self.calls.append(name);r0=u.reg_read(UC_ARM_REG_R0)
  if name=='pinctrl_dev_get_drvdata':value=RAM+0x3000
  elif name in ('memset','__memset'):
   n=u.reg_read(UC_ARM_REG_R2);assert RAM<=r0 and r0+n<RAM+0x20000;u.mem_write(r0,bytes(n));value=r0
  elif name=='snprintf':value=0
  elif name=='regulator_get':value=RAM+0x5000
  elif name=='regulator_get_voltage':value=3300000
  elif name=='of_machine_compatible_match':value=int(self.plus)
  else:value=0
  u.reg_write(UC_ARM_REG_R0,value);u.reg_write(UC_ARM_REG_PC,u.reg_read(UC_ARM_REG_LR))
 def memory(self,u,access,addr,length,value,unused):
  if PIO<=addr<PIO+4096:
   assert addr-PIO in (0x340,0x344) and length==4
   (self.writes if access==UC_MEM_WRITE else self.reads).append((addr-PIO,value))
  elif access==UC_MEM_WRITE:assert RAM<=addr and addr+length<RAM+0x20000,hex(addr)
 def run_pin(self,pin,plus):
  self.reset_ram();self.calls=[];self.reads=[];self.writes=[];self.plus=plus
  for off,value in [(0,PIO),(8,RAM+0x6000),(12,RAM+0x7000),(0xa0,0x340)]:self.u.mem_write(RAM+0x3000+off,struct.pack('<I',value))
  self.u.mem_write(RAM+0x6008,struct.pack('<I',0));self.u.mem_write(RAM+0x6018,struct.pack('<I',3));self.u.mem_write(PIO+0x340,struct.pack('<2I',0xa5a5a5a5,0x5a5a5a5a))
  for reg,value in [(UC_ARM_REG_R0,RAM),(UC_ARM_REG_R1,pin),(UC_ARM_REG_SP,RAM+0x1f000),(UC_ARM_REG_LR,p.STOP)]:self.u.reg_write(reg,value)
  self.u.emu_start(self.symbols['sunxi_pmx_request'],p.STOP,count=20000)
  assert self.u.reg_read(UC_ARM_REG_PC)==p.STOP and self.u.reg_read(UC_ARM_REG_R0)==0
  return struct.unpack('<2I',self.u.mem_read(PIO+0x340,8))

class PanelModel(p.KernelModel):
 drivers={'k2_panel_prepare','k2_panel_write','k2_rgb_byte','k2_panel_enable'}
 def code(self,u,addr,length,unused):
  names=self.functions.get(addr,set())
  if not names or names&self.drivers:return
  choices={'regulator_bulk_enable','gpiod_direction_output','gpiod_set_value_cansleep','msleep','usleep_range_state','__const_udelay','__udelay','__loop_const_udelay'}
  matches=names&choices;assert matches,(hex(addr),names)
  name=sorted(matches)[0];args=[u.reg_read(n) for n in (UC_ARM_REG_R0,UC_ARM_REG_R1,UC_ARM_REG_R2)]
  if name=='regulator_bulk_enable':assert args[:2]==[1,RAM+0x1000+72]
  elif name in ('gpiod_direction_output','gpiod_set_value_cansleep'):
   pointer,value=args[:2];assert pointer in self.lines and value in (0,1)
   line=self.lines[pointer];self.gpio_calls.append((name,line,value))
   old=self.levels[line];self.levels[line]=value
   if line=='CS' and old==1 and value==0:self.bits=[]
   if line=='SCL' and old==0 and value==1 and self.levels['CS']==0:
    self.bits.append(self.levels['SDA'])
    if len(self.bits)==9:
     self.frames.append(sum(bit<<(8-i) for i,bit in enumerate(self.bits)));self.bits=[]
   if line=='CS' and old==0 and value==1 and name=='gpiod_set_value_cansleep':
    assert not self.bits, len(self.bits)
  elif name=='msleep':self.delays.append(args[0])
  elif name=='usleep_range_state':assert args[0]%1000==0;self.delays.append(args[0]//1000)
  u.reg_write(UC_ARM_REG_R0,0);u.reg_write(UC_ARM_REG_PC,u.reg_read(UC_ARM_REG_LR))

m=BiasModel(args.vmlinux)
count=0
for bank in (1,3,4):
 for pin in range(bank*32,bank*32+32):
  assert m.run_pin(pin,True)==(0xa5a5a5a5,0x5a5a5a5a)
  assert not m.reads and not m.writes and 'regulator_get_voltage' not in m.calls;count+=1
for bank,plus in ((1,False),(3,False),(4,False),(5,True)):
 state=m.run_pin(bank*32,plus);assert len(m.writes)==2 and 'regulator_get_voltage' in m.calls
 assert state==(0xa5a5a5a5&~(1<<bank),0x5a5a5a5a&~(1<<bank))
result={'linked_preserved_bank_cases':count,'other_board_and_bank_controls':4,'bias_register_reads_or_writes_on_PB_PD_PE':0,'GPIO_PD22_shared_bank_preserved':True,'scope':'Linked GPIO-request instructions with regulator/locking services modeled; no hardware access.'}
bias_result = result

class LatchModel(p.KernelModel):
 drivers={'sunxi_pinctrl_gpio_set','sunxi_bank_offset'}
 def code(self,u,addr,length,unused):
  names=self.functions.get(addr,set())
  if not names or names&self.drivers:return
  if 'gpiochip_get_data' in names:value=RAM+0x3000
  elif names&{'_raw_spin_lock_irqsave','_raw_spin_unlock_irqrestore','arm_heavy_mb'}:value=0
  else:raise ValueError('Unexpected latch service: '+','.join(sorted(names)))
  u.reg_write(UC_ARM_REG_R0,value);u.reg_write(UC_ARM_REG_PC,u.reg_read(UC_ARM_REG_LR))
 def memory(self,u,access,addr,length,value,unused):
  if PIO<=addr<PIO+4096:
   if length!=4 or addr!=self.register:raise ValueError('Unexpected latch register access')
   (self.writes if access==UC_MEM_WRITE else self.reads).append((addr,value))
  elif access==UC_MEM_WRITE and not RAM<=addr<=RAM+0x20000-length:
   raise ValueError('Latch wrote outside modeled state')
 def run_latch(self,bank,bit,value,seed):
  self.reset_ram();self.reads=[];self.writes=[]
  # Pinned ARM32 sunxi_pinctrl: membase, dat_shadow, D1 bank_mem_size.
  for off,data in [(0,PIO),(0x88,RAM+0x9000),(0x94,0x30)]:
   self.u.mem_write(RAM+0x3000+off,struct.pack('<I',data))
  before=[seed]*8;self.u.mem_write(RAM+0x9000,struct.pack('<8I',*before))
  self.register=PIO+bank*0x30+0x10
  self.u.mem_write(self.register,struct.pack('<I',seed^0xffffffff))
  for reg,data in [(UC_ARM_REG_R0,RAM),(UC_ARM_REG_R1,bank*32+bit),(UC_ARM_REG_R2,value),
                   (UC_ARM_REG_SP,RAM+0x1f000),(UC_ARM_REG_LR,p.STOP)]:self.u.reg_write(reg,data)
  self.u.emu_start(self.symbols['sunxi_pinctrl_gpio_set'],p.STOP,count=20000)
  expected=(seed|(1<<bit)) if value else (seed&~(1<<bit))
  after=list(struct.unpack('<8I',self.u.mem_read(RAM+0x9000,32)));before[bank]=expected
  if (self.u.reg_read(UC_ARM_REG_PC)!=p.STOP or self.u.reg_read(UC_ARM_REG_R0)!=0 or
      self.reads or self.writes!=[(self.register,expected)] or after!=before):
   raise ValueError('GPIO latch shadow did not preserve unrelated bits/banks')

m=LatchModel(args.vmlinux);latch_cases=0
for bank in (1,3,4):
 for bit in range(32):
  for value in (0,1):
   for seed in (0,0xffffffff,0xa5a5a5a5,0x5a5a5a5a):
    m.run_latch(bank,bit,value,seed);latch_cases+=1

m=PanelModel(args.vmlinux);m.reset_ram();m.frames=[];m.bits=[];m.delays=[];m.gpio_calls=[];m.lines={RAM+0x7000:'RESET',RAM+0x7010:'SCL',RAM+0x7020:'SDA',RAM+0x7030:'CS',RAM+0x7040:'AUX'};m.levels={v:0 for v in m.lines.values()}
ctx=RAM+0x1000;m.u.mem_write(ctx,bytes(256))
for off,value in [(104,1),(108,RAM+0x7000),(112,RAM+0x7010),(116,RAM+0x7020),(120,RAM+0x7030),(124,RAM+0x7040)]:m.u.mem_write(ctx+off,struct.pack('<I',value))
m.u.mem_write(ctx+129,b'\1')
for operation in ('k2_panel_prepare','k2_panel_enable'):
 for r,v in [(UC_ARM_REG_R0,ctx),(UC_ARM_REG_SP,RAM+0x1f000),(UC_ARM_REG_LR,p.STOP)]:m.u.reg_write(r,v)
 m.u.emu_start(m.symbols[operation],p.STOP,count=1000000)
 assert m.u.reg_read(UC_ARM_REG_PC)==p.STOP and m.u.reg_read(UC_ARM_REG_R0)==0
stock=json.loads(args.stock_panel_audit.read_text())
assert m.frames==stock['frames']
assert m.delays==[50,50,150]+[row['delay_ms'] for row in stock['commands'] if row['delay_ms']],m.delays
mode=struct.unpack('<I10HI',m.u.mem_read(m.symbols['k2_stock_gc9503_rgb_mode'],28));assert mode==(25000,480,490,500,510,0,800,820,824,844,0,10),mode
assert [v for op,line,v in m.gpio_calls if line=='RESET']==[1,0,1]
assert [v for op,line,v in m.gpio_calls if line=='AUX']==[0]
result={'actual_linked_SPI_frames_match_stock':len(m.frames),'reset_and_command_delays_match_stock':True,'stock_25MHz_RGB_mode_verified':True,'auxiliary_GPIO_matches_stock_low_level':True,'scope':'Actual linked panel prepare/enable and SPI bit generation with GPIO/regulator/delay services modeled; no optical or electrical hardware validation.'}
panel_result = result

result = {'boot_bias': bias_result, 'panel': panel_result,
          'latch_shadow': {'cases_passed': latch_cases, 'no_input_level_read_modify_write': True},
          'pinctrl_sources': PINCTRL_SOURCES,
          'vmlinux_sha256': hashlib.sha256(args.vmlinux.read_bytes()).hexdigest(),
          'boot_image_sha256': hashlib.sha256((args.image / 'boot.img').read_bytes()).hexdigest(),
          'audit_script_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
with args.output.open('x') as stream:
    json.dump(result, stream, indent=2)
    stream.write('\n')
print('Linked peripheral audit passed: 96 preserved-bank cases, four controls, 768 latch-shadow cases and 487 stock panel frames.')
