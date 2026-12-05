#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Boot a same-size candidate at stock addresses on QEMU virt; never accesses a printer."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import time
import socket
import tempfile
import importlib.util
import re
import zlib

ROOT = Path(__file__).resolve().parents[2]


def geometry(image, kernel):
    if image[:8]!=b'ANDROID!' or len(image)<2048:
        raise ValueError('Expected an Android boot image')
    length,entry=struct.unpack_from('<II',image,8)
    fdt_size=struct.unpack_from('<I',image,1648)[0]
    fdt_address=struct.unpack_from('<Q',image,1652)[0]
    if entry!=0x40008000 or fdt_address not in (0x41800000,0x42800000) or length<=len(kernel) or length>16*1024*1024:
        raise ValueError('Unexpected stock-entry geometry')
    if 0x40010000+((length+3)&~3)>0x41000000:
        raise ValueError('Payload would overlap the emulated entry trampoline')
    payload=image[2048:2048+length]
    if not payload.startswith(kernel) or payload[len(kernel):len(kernel)+4]!=b'\xd0\x0d\xfe\xed':
        raise ValueError('Expected the exact candidate kernel followed by its appended tree')
    tree_size=struct.unpack_from('>I',payload,len(kernel)+4)[0]
    if len(payload)!=length or tree_size!=length-len(kernel) or not tree_size<=fdt_size<=131072:
        raise ValueError('Unexpected appended/separate tree lengths')
    return length,entry,tree_size,fdt_size,fdt_address


def pad_tree(data,size):
    if len(data)<40 or data[:4]!=b'\xd0\x0d\xfe\xed' or struct.unpack_from('>I',data,4)[0]!=len(data) or len(data)>size:
        raise ValueError('Virtual tree cannot fit the original tree allocation')
    data=bytearray(data+bytes(size-len(data)));struct.pack_into('>I',data,4,size)
    return bytes(data)


def image_prefix(kernel):
    for index,match in enumerate(re.finditer(b'\x1f\x8b\x08',kernel)):
        if index>=32:break
        try:
            stream=zlib.decompressobj(31)
            data=stream.decompress(kernel[match.start():],64*1024*1024+1)
        except zlib.error:continue
        if stream.eof and 1024*1024<=len(data)<=64*1024*1024 and b'Linux version ' in data:
            return data[:256]
    raise ValueError('No bounded Linux Image payload found inside zImage')


def protected_regions(properties):
    root='/reserved-memory'
    if any(properties.get((root,key))!=struct.pack('>I',1) for key in ('#address-cells','#size-cells')):
        raise ValueError('Expected reviewed 32-bit reserved-memory layout')
    result=[]
    for (path,name),value in properties.items():
        if path.startswith(root+'/') and name=='reg':
            if len(value)!=8:raise ValueError('Unexpected reserved region format')
            address,size=struct.unpack('>2I',value)
            if not size or not 0x42000000<=address<address+size<=0x42300000:
                raise ValueError('Unreviewed coprocessor reservation')
            result.append((address,size))
    if not result:raise ValueError('Missing coprocessor reservations')
    result.sort()
    if any(a+n>b for (a,n),(b,_) in zip(result,result[1:])):
        raise ValueError('Overlapping coprocessor reservations')
    return result


class Remote:
    """Minimal bounded GDB remote exchange over a private Unix socket."""
    def __init__(self,path):
        self.socket=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.socket.settimeout(65)
        deadline=time.monotonic()+5
        while True:
            try:self.socket.connect(path);break
            except (FileNotFoundError,ConnectionRefusedError):
                if time.monotonic()>=deadline:raise
                time.sleep(.02)
    def exchange(self,command):
        data=command.encode();self.socket.sendall(b'$'+data+b'#'+('%02x'%(sum(data)&255)).encode())
        while True:
            byte=self.socket.recv(1)
            if not byte:raise ValueError('GDB socket closed')
            if byte==b'$':break
        payload=bytearray()
        while True:
            byte=self.socket.recv(1)
            if not byte or len(payload)>65536:raise ValueError('Invalid GDB packet')
            if byte==b'#':break
            payload.extend(byte)
        checksum=b''
        while len(checksum)<2:
            chunk=self.socket.recv(2-len(checksum))
            if not chunk:raise ValueError('GDB checksum was truncated')
            checksum+=chunk
        if int(checksum,16)!=(sum(payload)&255):raise ValueError('GDB checksum mismatch')
        self.socket.sendall(b'+')
        return bytes(payload)
    def read_memory(self,address,size):
        result=bytearray()
        while len(result)<size:
            count=min(4096,size-len(result))
            reply=self.exchange('m%x,%x'%(address+len(result),count))
            data=bytes.fromhex(reply.decode())
            if len(data)!=count:raise ValueError('Unexpected memory-read size')
            result.extend(data)
        return bytes(result)
    def read_prefix(self,address):return self.read_memory(address,256)


def checked_inputs(args):
    image=(args.image/'boot.img').read_bytes();kernel=(args.image/'zImage').read_bytes()
    manifest=json.loads((args.image/'manifest.json').read_text())
    if manifest.get('model') not in ('k2-plus','k2-pro'):raise ValueError('Unsupported candidate model')
    tree_name=manifest['model']+'.dtb'
    tree=(args.image/tree_name).read_bytes()
    expected_prefix=image_prefix(kernel)
    spec=importlib.util.spec_from_file_location('tree_reader',(ROOT / 'compatibility-check/developer/wireless-diagnostic.py'))
    parser_module=importlib.util.module_from_spec(spec);spec.loader.exec_module(parser_module)
    _,properties,_=parser_module.tree_properties(tree)
    regions=protected_regions(properties)
    for name,data in [('boot.img',image),('zImage',kernel),(tree_name,tree)]:
        if hashlib.sha256(data).hexdigest()!=manifest['files'][name]:raise ValueError('Candidate hash mismatch')
    length,entry,tree_size,fdt_size,fdt_address=geometry(image,kernel)
    return image, kernel, manifest, expected_prefix, regions, (length, entry, tree_size, fdt_size, fdt_address)


def prepare_external_root(args, manifest, output, image, marker, command_line):
    begin = end = slotlog = outside_before = vm = digest = None
    disk = None
    if args.rootfs:
        if manifest.get('profile') != 'minimal-paired-boot' or manifest.get('installable') is not False:
            raise ValueError('External-root handoff requires an offline minimal paired image')
        rm=json.loads((args.rootfs/'manifest.json').read_text())
        if (rm.get('profile')!='k2-minimal-trial' or rm.get('contains_printer_identity') is not False or
                rm.get('kernel_sha256')!=manifest['files']['zImage']):
            raise ValueError('External rootfs does not match the selected kernel')
        rootfs=args.rootfs/'rootfs.squashfs'
        digest=hashlib.sha256(rootfs.read_bytes()).hexdigest()
        if digest!=rm['artifacts']['rootfs.squashfs']['sha256'] or digest!=manifest['rootfs_sha256']:
            raise ValueError('External rootfs checksum mismatch')
        def load(name,filename):
            spec=importlib.util.spec_from_file_location(name,(ROOT / filename))
            result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result);return result
        vm=load('minimal_root_vm','compatibility-check/developer/smoke-minimal-rootfs.py')
        disk,begin,end,_,slotlog=vm.paired_disk(output,rootfs,args.image,args.image/'zImage','valid')
        with disk.open('r+b') as target:
            target.seek(40960*512);target.write(slotlog.arm(image,journal=True))
        outside_before=vm.digest_outside_log(disk,begin,end)
        command_line=('console=ttyAMA0 root=/dev/vda7 rootfstype=squashfs ro init=/usr/sbin/k2-minimal-init '
                      'panic=0 k2_slot_log=1 k2_kernel_test=1 k2_minimal_trial=1 '+marker.decode())
    return disk, begin, end, slotlog, outside_before, vm, digest, command_line


def prepare_virtual_payload(args, output, command_line, regions, kernel, geometry, marker, wrong):
    length, entry, tree_size, fdt_size, fdt_address = geometry
    machine='virt,virtualization='+('on' if args.mode=='hyp' else 'off')
    base=[str(args.qemu.resolve()),'-M',machine,'-cpu','cortex-a7','-smp','2','-m','512','-nodefaults','-display','none','-no-reboot']
    raw=output/'raw.dtb'
    subprocess.run(base+['-machine','dumpdtb='+str(raw),'-kernel',str(args.image/'zImage'),'-append',command_line],check=True,capture_output=True,timeout=15)
    dts=subprocess.check_output([str(args.dtc.resolve()),'-I','dtb','-O','dts',str(raw)],stderr=subprocess.DEVNULL).decode()
    # Reserve a synthetic entry-mode observation word outside both load/work areas.
    reservations='\n/memreserve/ 0x4f000000 0x1000;'+''.join('\n/memreserve/ %#x %#x;'%(address,size) for address,size in regions)
    dts=dts.replace('/dts-v1/;','/dts-v1/;'+reservations,1)
    packed=subprocess.check_output([str(args.dtc.resolve()),'-I','dts','-O','dtb','-p','0'],input=dts.encode(),stderr=subprocess.DEVNULL)
    appended=pad_tree(packed,tree_size);passed=pad_tree(packed.replace(marker,wrong),fdt_size)
    if packed.count(marker)!=1 or len(marker)!=len(wrong):raise ValueError('Ambiguous virtual-tree marker')
    (output/'passed.dtb').write_bytes(passed)
    payload=kernel+appended
    if len(payload)!=length:raise ValueError('The substituted payload changed candidate geometry')
    rounded=(length+3)&~3
    (output/'payload.bin').write_bytes(payload+bytes(rounded-length))
    return base, passed, payload, rounded


def build_entry(args, output, entry, rounded, fdt_address):
    source=f'''.syntax unified
.arm
.global _start
_start:
 mrs r6,cpsr
 ldr r7,=0x4f000000
 str r6,[r7]
 ldr r3,=0x40010000
 ldr r4,={entry:#x}
 ldr r5,={rounded}
1:
 ldr r6,[r3],#4
 str r6,[r4],#4
 subs r5,r5,#4
 bne 1b
 mov r0,#0
 ldr r1,=0x1029
 ldr r2,={fdt_address:#x}
 ldr pc,={entry:#x}
'''
    (output/'entry.S').write_text(source)
    subprocess.run([args.cross_compile+'as','-o',str(output/'entry.o'),str(output/'entry.S')],check=True)
    subprocess.run([args.cross_compile+'objcopy','-O','binary',str(output/'entry.o'),str(output/'entry.bin')],check=True)


def run_guest(args, output, base, disk, regions, entry, fdt_address, expected_prefix):
    console=output/'console.log'
    command=base+['-kernel',str(output/'payload.bin'),'-serial','file:'+str(console),'-monitor','stdio',
                  '-device',f'loader,file={output / "passed.dtb"},addr={fdt_address:#x},force-raw=on',
                  '-device',f'loader,file={output / "entry.bin"},addr=0x41000000,force-raw=on',
                  '-device','loader,addr=0x41000000,cpu-num=0']
    if disk:
        command+=['-drive','if=none,id=root,format=raw,file='+str(disk),'-device','virtio-blk-device,drive=root']
    gdb_directory=tempfile.TemporaryDirectory(prefix='k2-boot-gdb-')
    gdb_path=str(Path(gdb_directory.name)/'remote.sock')
    command+=['-S','-gdb','unix:'+gdb_path+',server=on,wait=off']
    for index,(address,size) in enumerate(regions):
        region=output/('reserved-'+str(index)+'.bin');region.write_bytes(b'\xa5'*size)
        command+=['-device',f'loader,file={region},addr={address:#x},force-raw=on']
    process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    remote=None
    try:
        remote=Remote(gdb_path)
        remote.exchange('?')
        breakpoint='Z1,%x,4'%entry;clear='z1,%x,4'%entry
        if remote.exchange(breakpoint)!=b'OK':raise ValueError('Hardware breakpoint unavailable')
        if not remote.exchange('c').startswith((b'T05',b'S05')):raise ValueError('Compressed entry was not reached')
        before=remote.read_prefix(fdt_address)
        reserved_before=all(remote.read_memory(address,size)==b'\xa5'*size for address,size in regions)
        remote.exchange(clear)
        if not remote.exchange('s').startswith((b'T05',b'S05')):raise ValueError('Entry step failed')
        if remote.exchange(breakpoint)!=b'OK':raise ValueError('Second entry breakpoint unavailable')
        if not remote.exchange('c').startswith((b'T05',b'S05')):raise ValueError('Decompressed entry was not reached')
        after_decompression=remote.read_prefix(fdt_address)
        entry_mode_word=remote.read_memory(0x4f000000,4)
        decompressed_entry_matches=remote.read_prefix(entry)==expected_prefix
        reserved_after=all(remote.read_memory(address,size)==b'\xa5'*size for address,size in regions)
        remote.exchange(clear)
        (output/'before-decompression.bin').write_bytes(before)
        (output/'after-decompression.bin').write_bytes(after_decompression)
        if remote.exchange('D')!=b'OK':raise ValueError('QEMU detach failed')
        remote.socket.close()
        deadline=time.monotonic()+60
        while process.poll() is None and time.monotonic()<deadline:
            if console.exists() and (b'reboot: Restarting system' if disk else b'diagnostic-startup-complete') in console.read_bytes():break
            time.sleep(.1)
        commands=f'pmemsave {fdt_address:#x} 256 "{output / "passed-prefix.bin"}"\npmemsave 0x4f000000 4 "{output / "entry-mode.bin"}"\nquit\n'
        monitor,_=process.communicate(commands.encode(),timeout=5);(output/'monitor.log').write_bytes(monitor)
    finally:
        if remote is not None:remote.socket.close()
        if process.poll() is None:process.kill();process.wait(timeout=5)
        gdb_directory.cleanup()
    return console, before, after_decompression, entry_mode_word, decompressed_entry_matches, reserved_before, reserved_after


def verify_result(args, output, kernel, passed, payload, geometry, regions, marker, wrong, external, observed):
    length, entry, _, _, fdt_address = geometry
    disk, begin, end, slotlog, outside_before, vm, digest, _ = external
    console, before, after_decompression, entry_mode_word, decompressed_entry_matches, reserved_before, reserved_after = observed
    text=console.read_bytes() if console.exists() else b''
    prefix=(output/'passed-prefix.bin').read_bytes() if (output/'passed-prefix.bin').exists() else b''
    raw_mode=(output/'entry-mode.bin').read_bytes() if (output/'entry-mode.bin').exists() else entry_mode_word
    mode=struct.unpack('<I',raw_mode)[0]&31 if len(raw_mode)==4 else None
    result={'schema':1,'diagnostic_startup_complete':b'diagnostic-startup-complete' in text,
            'appended_tree_selected':marker in text and wrong not in text,'passed_FDT_prefix_preserved_through_decompression':before==passed[:256] and after_decompression==before,
            'passed_FDT_prefix_retained_at_userspace':prefix==passed[:256] if prefix else None,
            'overwriting_zimage_offset':kernel.find(after_decompression[:64]) if after_decompression!=before else None,
            'decompressed_entry_matches_candidate':decompressed_entry_matches,
            'coprocessor_reservations_preserved':reserved_before and reserved_after,
            'protected_ranges':[{'address':hex(address),'bytes':size} for address,size in regions],
            'entry_mode_correct':mode==({'svc':0x13,'hyp':0x1a}[args.mode]),'observed_mode':mode,
            'payload_size_preserved':len(payload)==length,'payload_bytes':length,'kernel_entry':hex(entry),
            'passed_FDT':hex(fdt_address),'zimage_sha256':hashlib.sha256(kernel).hexdigest(),
            'scope':'Actual candidate kernel/userspace at stock header addresses and unchanged payload size; substituted QEMU virt tree and entry trampoline. No T113 peripherals, stock bootloader or secure monitor execution.'}
    startup_key='diagnostic_startup_complete'
    if disk:
        with disk.open('rb') as source:
            source.seek(40960*512);boot_bytes=source.read(slotlog.SLOT_SIZE)
        early=slotlog.recover_record(boot_bytes);final=slotlog.recover_record(boot_bytes,final=True)
        startup_key='external_rootfs_startup_complete'
        result.update(external_rootfs_startup_complete=b'minimal-linux-rootfs-entered' in early and b'minimal-linux-base-ready' in final,
                      kernel_root_guard=b'K2 minimal root policy accepted read-only external root' in text,
                      unique_init_entry=b'minimal-linux-unique-init-entered' in text,
                      bounded_return_requested=b'minimal-linux-reboot-requested' in final,
                      outside_log_bytes_unchanged=outside_before==vm.digest_outside_log(disk,begin,end),
                      external_rootfs_read_only=b'VFS: Mounted root (squashfs filesystem) readonly' in text,
                      rootfs_sha256=digest)
        result['scope']+=' External rootfsB on disposable virtio GPT; actual paired boot image guards the B-tail logger. No physical boot/recovery qualification.'
    (output/'result.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))
    checks=[startup_key,'appended_tree_selected','passed_FDT_prefix_preserved_through_decompression','entry_mode_correct','payload_size_preserved','decompressed_entry_matches_candidate','coprocessor_reservations_preserved']
    if disk:checks+=['bounded_return_requested','outside_log_bytes_unchanged','external_rootfs_read_only','kernel_root_guard','unique_init_entry']
    return all(result[k] for k in checks)


def smoke(args):
    image, kernel, manifest, expected_prefix, regions, dimensions = checked_inputs(args)
    _, entry, _, _, fdt_address = dimensions
    output=args.output.resolve()
    if any(x in str(output) for x in ('\n','\r','"')):raise ValueError('Unsupported monitor output path')
    output.mkdir(mode=0o700,parents=True,exist_ok=False)
    marker=b'k2_selected_tree=appended';wrong=b'k2_selected_tree=passedxx'
    command_line='console=ttyAMA0 rdinit=/init init=/k2-diagnostic-no-fallback panic=0 k2_slot_log=1 k2_kernel_test=1 '+marker.decode()
    external = prepare_external_root(args, manifest, output, image, marker, command_line)
    disk, _, _, _, _, _, _, command_line = external
    base, passed, payload, rounded = prepare_virtual_payload(
        args, output, command_line, regions, kernel, dimensions, marker, wrong)
    build_entry(args, output, entry, rounded, fdt_address)
    observed = run_guest(args, output, base, disk, regions, entry, fdt_address, expected_prefix)
    return verify_result(args, output, kernel, passed, payload, dimensions, regions, marker, wrong,
                         external, observed)


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--qemu',type=Path,required=True);parser.add_argument('--dtc',type=Path,required=True)
    parser.add_argument('--rootfs',type=Path,help='Assembled minimal trial rootfs; use a disposable rootfsB disk instead of built-in initramfs')
    parser.add_argument('--mode',choices=['svc','hyp'],default='svc');parser.add_argument('--cross-compile',default='arm-linux-gnueabihf-')
    raise SystemExit(0 if smoke(parser.parse_args()) else 1)
