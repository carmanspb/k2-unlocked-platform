#!/usr/bin/env python3
import argparse,subprocess,struct,json,tempfile
from pathlib import Path
from unicorn import *
from unicorn.arm_const import *
parser=argparse.ArgumentParser(description="Audit ARM's actual appended-DTB selection instructions.")
parser.add_argument('--image',type=Path,required=True,help='Prepared diagnostic artifact directory')
parser.add_argument('--compressed-elf',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
kernel=(args.image/'zImage').read_bytes()
manifest=json.loads((args.image/'manifest.json').read_text())
tree=(args.image/(manifest['model']+'.dtb')).read_bytes()
boot=(args.image/'boot.img').read_bytes()
payload=boot[2048:2048+struct.unpack_from('<I',boot,8)[0]]
assert payload.startswith(kernel)
# Distinguish a bootloader-edited passed tree from the original appended copy.
model={'k2-plus':b'Creality K2 Plus','k2-pro':b'Creality K2 Pro'}[manifest['model']]
assert tree.count(model+b'\0')==1
passed=tree.replace(model+b'\0',b'X'*len(model)+b'\0',1)
with tempfile.TemporaryDirectory() as temporary:
 raw=Path(temporary)/'zImage'
 subprocess.run(['arm-linux-gnueabihf-objcopy','-O','binary','-R','.comment','-S',str(args.compressed_elf),str(raw)],check=True)
 if raw.read_bytes()!=kernel:raise ValueError('Compressed ELF does not match the candidate zImage')
symbols={}
for line in subprocess.check_output(['arm-linux-gnueabihf-nm','-an',str(args.compressed_elf)],text=True).splitlines():
 fields=line.split()
 if len(fields)==3 and fields[2] in ['restart','dtb_check_done','_edata']:symbols[fields[2]]=int(fields[0],16)
assert symbols['_edata']==len(kernel)
results=[]
for appended,content in [(False,kernel),(True,kernel+tree),('candidate',payload)]:
 K=0x40008000;F=struct.unpack_from('<Q',boot,1652)[0]
 assert 0x40000000<=F and F+len(passed)<=0x43000000
 u=Uc(UC_ARCH_ARM,UC_MODE_ARM);u.mem_map(0x40000000,0x3000000)
 # A candidate without an appended tree must clear any stale probe word.
 if appended=='candidate':u.mem_write(K+len(kernel),tree)
 u.mem_write(K,content);u.mem_write(F,passed)
 u.reg_write(UC_ARM_REG_R4,K|1);u.reg_write(UC_ARM_REG_R7,0x1029);u.reg_write(UC_ARM_REG_R8,F)
 stop=K+symbols['dtb_check_done']
 def hook(uc,address,size,data):
  if address==stop:u.emu_stop()
 u.hook_add(UC_HOOK_CODE,hook)
 u.emu_start(K+symbols['restart'],stop,count=100000)
 assert u.reg_read(UC_ARM_REG_PC)==stop
 pointer=u.reg_read(UC_ARM_REG_R8)
 use_appended=appended if appended!='candidate' else manifest['linux_device_tree']=='appended-diagnostic-tree'
 assert pointer==(K+len(kernel) if use_appended else F)
 assert bytes(u.mem_read(pointer,len(tree)))==(tree if use_appended else passed)
 results.append({'appended':appended,'selected_tree':hex(pointer),'selection_correct':True,'bootloader_tree_edits_preserved':not use_appended,'scope':'actual compressed restart/tree selection including atags_to_fdt with modeled entry registers; stopped before decompression/hardware'})
print(json.dumps(results,indent=2));args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(results,indent=2)+'\n')
