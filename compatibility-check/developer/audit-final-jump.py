#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Execute stock's final jump routine after executing its ramdisk preparation block."""
import argparse,struct,json,hashlib
from pathlib import Path
from unicorn import *
from unicorn.arm_const import *
B=0x43000000;M=0x50000000;D=0x51000000;K=0x40008000;STOP=M+0x1fff0
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--bootloader',type=Path,required=True)
parser.add_argument('--image',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
binary=args.bootloader.read_bytes()
if hashlib.sha256(binary).hexdigest()!='fbc89950404afd009cfcedf7c9551b329152ed70141e425367daa5e3d4df7506':
 raise ValueError('Unsupported stock bootloader payload')
paths={'candidate':args.image}
results=[]
for name,path in paths.items():
 image=path.read_bytes();size=struct.unpack_from('<I',image,8)[0];tree_size=struct.unpack_from('<I',image,1648)[0]
 offset=2048+((size+2047)//2048)*2048;tree=image[offset:offset+tree_size]
 F=struct.unpack_from('<Q',image,1652)[0]
 assert 0x40000000 <= F and F+len(tree) <= 0x43000000
 assert tree[:4]==b'\xd0\x0d\xfe\xed'
 for secure in [False,True]:
  u=Uc(UC_ARCH_ARM,UC_MODE_THUMB)
  for addr,length in [(B,0x200000),(M,0x20000),(D,len(image)),(0x40000000,0x3000000)]:u.mem_map(addr,length)
  u.mem_write(B,binary);u.mem_write(D,image);u.mem_write(K,image[2048:2048+size])
  images=M+0x4000;gd=M+0x2000;bd=M+0x3000
  u.mem_write(gd,struct.pack('<I',bd));u.mem_write(bd+0x40,struct.pack('<II',0x1029,0x40000100))
  u.mem_write(images+0x60,struct.pack('<I',K));u.mem_write(images+0x6c,struct.pack('<II',D+offset,len(tree)))
  u.reg_write(UC_ARM_REG_R9,gd);u.reg_write(UC_ARM_REG_R0,images);u.reg_write(UC_ARM_REG_R1,0)
  u.reg_write(UC_ARM_REG_SP,M+0x18000);u.reg_write(UC_ARM_REG_LR,STOP|1)
  reached=[];stubs=[];env={};preparing=True
  def string(p):return bytes(u.mem_read(p,256)).split(b'\0')[0].decode()
  def ret(n=0):u.reg_write(UC_ARM_REG_R0,n);u.reg_write(UC_ARM_REG_PC,u.reg_read(UC_ARM_REG_LR))
  def hook(uc,address,length,userdata):
   a,b,c,d=[u.reg_read(r) for r in [UC_ARM_REG_R0,UC_ARM_REG_R1,UC_ARM_REG_R2,UC_ARM_REG_R3]]
   if preparing and address==B+0x628e:u.emu_stop()
   elif address in [K,B+0xb48]:
    reached.append({'route':'secure-monitor' if address==B+0xb48 else 'direct','arguments':[a,b,c,d]});u.emu_stop()
   elif address==STOP:raise RuntimeError('Jump routine returned without kernel entry')
   elif address==B+0xde08:assert string(a)=='machid';ret(0)
   elif address==B+0xde58:
    key=string(a);ret(env.get(key,b))
   elif address==B+0xdb84:env[string(a)]=b;ret()
   elif address==B+0x4628:assert string(a)=='init_boot';ret(0xffffffff)
   elif address==B+0x7a0f8:ret(0 if bytes(u.mem_read(a,c))==bytes(u.mem_read(b,c)) else 1)
   elif address==B+0x7a24a:
    if c:u.mem_write(a,bytes(u.mem_read(b,c)))
    ret(a)
   elif address==B+0x10a0:u.mem_write(a,bytes(u.mem_read(b,c)));ret(a)
   elif address in [B+0x5e60,B+0xdf9c,B+0x10724]:ret()
   elif address in [B+0x27d2,B+0xc6c]:stubs.append(hex(address));ret()
   elif address==B+0x2434:ret(1 if secure else 0)
   elif address==B+0x25da:ret(0)
  u.hook_add(UC_HOOK_CODE,hook)
  # No external initrd: execute actual v2 ramdisk address/checksum setup.
  # Partition lookup and memmove remain modeled; RAM starts zero-filled.
  assert struct.unpack_from('<I',image,16)[0]==0
  u.reg_write(UC_ARM_REG_R4,D)
  u.emu_start(B+0x6107,B+0x628e,count=100000)
  assert u.reg_read(UC_ARM_REG_PC)==B+0x628e
  assert env['load_dtb_addr']==F and env['ramdisk_start']==0x41000000 and env['ramdisk_size']==0
  preparing=False
  u.reg_write(UC_ARM_REG_R0,images);u.reg_write(UC_ARM_REG_R1,0)
  u.reg_write(UC_ARM_REG_SP,M+0x18000);u.reg_write(UC_ARM_REG_LR,STOP|1)
  u.emu_start(B+0x1481,STOP,count=100000)
  assert len(reached)==1
  entry_args=reached[0]['arguments']
  assert entry_args[:3]==([0x8000ff04,K,F] if secure else [0,0x1029,F])
  if secure:assert entry_args[3]==1
  assert bytes(u.mem_read(F,len(tree)))==tree
  results.append({'image':name,'route':reached[0]['route'],'kernel_entry':hex(K),'passed_tree':hex(F),'tree_copy_correct':True,'entry_arguments_correct':True,'runtime_environment':{key:hex(value) for key,value in env.items()},'scope':'actual empty-ramdisk preparation and final jump with modeled prepared images, zero-filled RAM and monitor availability; partition lookup, memory copy and hardware cleanup stubbed; no monitor/kernel executed','cleanup_stubs':stubs})
args.output.parent.mkdir(parents=True,exist_ok=True)
args.output.write_text(json.dumps(results,indent=2)+'\n')
print(json.dumps(results,indent=2))
