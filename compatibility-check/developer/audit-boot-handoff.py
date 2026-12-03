#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Audit bounded Android parsing routines from the pinned stock bootloader."""
import argparse,struct,json,hashlib
from pathlib import Path
from unicorn import *
from unicorn.arm_const import *
B=0x43000000;DATA=0x51000000;MEM=0x50000000;STOP=MEM+0x1fff0
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--bootloader',type=Path,required=True)
parser.add_argument('--stock-image',type=Path,required=True)
parser.add_argument('--candidate',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
boot=args.bootloader.read_bytes()
if hashlib.sha256(boot).hexdigest()!='fbc89950404afd009cfcedf7c9551b329152ed70141e425367daa5e3d4df7506':
 raise ValueError('Unsupported bootloader: offsets are specific to the inspected stock payload')
images={'stock':args.stock_image,'candidate':args.candidate}
results=[]
for name,path in images.items():
 image=path.read_bytes();env={'bootargs':'console=ttyS0,115200 root=/dev/mmcblk0p6 init=/sbin/init k2_diagnostic_trial=1'}
 row={'image':name,'bootloader_sha256':hashlib.sha256(boot).hexdigest(),
      'scope':'Android parser routines; external services stubbed; no Linux execution'}
 for function in ['kernel','fdt']:
  u=Uc(UC_ARCH_ARM,UC_MODE_THUMB);u.mem_map(B,0x200000);u.mem_write(B,boot);u.mem_map(DATA,len(image));u.mem_write(DATA,image);u.mem_map(MEM,0x20000)
  u.reg_write(UC_ARM_REG_SP,MEM+0x18000);u.reg_write(UC_ARM_REG_LR,STOP|1);u.reg_write(UC_ARM_REG_R0,DATA)
  def string(p):return bytes(u.mem_read(p,2048)).split(b'\0')[0].decode()
  def ret(n=0):u.reg_write(UC_ARM_REG_R0,n);u.reg_write(UC_ARM_REG_PC,u.reg_read(UC_ARM_REG_LR))
  def hook(uc,address,size,data):
   a,b,c=[u.reg_read(r) for r in [UC_ARM_REG_R0,UC_ARM_REG_R1,UC_ARM_REG_R2]]
   if address==STOP:u.emu_stop()
   elif address==B+0x7a0f8:ret(0 if bytes(u.mem_read(a,c))==bytes(u.mem_read(b,c)) else 1)
   elif address==B+0x7a132:ret(len(string(a)))
   elif address==B+0x7a084:u.mem_write(a,bytes(u.mem_read(b,c)));ret(a)
   elif address==B+0x7a074:u.mem_write(a,string(b).encode()+b'\0');ret(a)
   elif address==B+0x7a09c:u.mem_write(a+len(string(a)),string(b).encode()+b'\0');ret(a)
   elif address==B+0xde08:
    value=env.get(string(a));p=MEM+0x5000
    if value is not None:u.mem_write(p,value.encode()+b'\0')
    ret(p if value is not None else 0)
   elif address==B+0x10c34:assert a<4096;ret(MEM+0x8000)
   elif address==B+0xdb30:env[string(a)]=string(b);ret()
   elif address==B+0x7aee8:ret()
   elif address==B+0x4658:
    assert string(a)=='boot'
    row['partition_lookup_model']='boot absent; flash-read branch not exercised'
    ret()
   elif address==B+0x76ff4:
    assert bytes(u.mem_read(a,4))==b'\xd0\x0d\xfe\xed';ret()
  u.hook_add(UC_HOOK_CODE,hook)
  if function=='kernel':
   u.reg_write(UC_ARM_REG_R2,MEM+0x1000);u.reg_write(UC_ARM_REG_R3,MEM+0x1004);start=B+0x11c11
  else:
   u.reg_write(UC_ARM_REG_R1,MEM+0x1000);u.reg_write(UC_ARM_REG_R2,MEM+0x1004);start=B+0x12155
  u.emu_start(start,STOP,count=100000)
  assert u.reg_read(UC_ARM_REG_PC)==STOP
  pointer,length=struct.unpack('<II',u.mem_read(MEM+0x1000,8));status=u.reg_read(UC_ARM_REG_R0)
  if function=='kernel':
   assert status==0 and pointer==DATA+2048 and length==struct.unpack_from('<I',image,8)[0]
   assert 'k2_diagnostic_trial=1' in env['bootargs']
   if name=='candidate':
    assert 'rdinit=/init' in env['bootargs'] and 'panic=0' in env['bootargs']
    assert [t for t in env['bootargs'].split() if t.startswith('init=')][-1]=='init=/k2-diagnostic-no-fallback'
    if b'k2_slot_log=1' in image[64:576]:
     assert 'k2_slot_log=1' in env['bootargs'].split()
     row['slot_log_boot_flag_preserved']=True
   row['kernel_payload_pointer_and_size_correct']=True;row['diagnostic_arguments_preserved']=name=='candidate'
  else:
   wanted=struct.unpack_from('<I',image,1648)[0];assert length==wanted and status==0
   assert pointer==DATA+2048+((struct.unpack_from('<I',image,8)[0]+2047)//2048)*2048
   assert bytes(u.mem_read(pointer,length))==image[pointer-DATA:pointer-DATA+length]
   row['separate_fdt_pointer_size_and_magic_correct']=True
 results.append(row)
print(json.dumps(results,indent=2))
args.output.parent.mkdir(parents=True,exist_ok=True)
args.output.write_text(json.dumps(results,indent=2)+'\n')
