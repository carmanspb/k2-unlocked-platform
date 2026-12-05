#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Audit RAM control-tree selection through the pinned stock bootm jump boundary."""
import argparse, struct, json, collections, hashlib, importlib.util, os
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE, UC_HOOK_MEM_INVALID
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R9, UC_ARM_REG_SP

ROOT = Path(__file__).resolve().parents[2]
B = 0x43000000
M = 0x50000000
D = 0x51000000
STOP = M + 131056
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--bootloader', type=Path, required=True)
parser.add_argument('--image', type=Path, required=True)
parser.add_argument('--initial-tree', type=Path, required=True, help='Local initial-control-tree fixture; keep printer-derived inputs private')
parser.add_argument('--model', choices=['k2-plus', 'k2-pro'], required=True)
parser.add_argument('--selection', choices=['control', 'working', 'none'], default='control')
parser.add_argument('--secure', action='store_true', help='Stop at secure-monitor boundary; no monitor execution')
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
os.umask(0o077)
boot = args.bootloader.read_bytes()
image = args.image.read_bytes()
if hashlib.sha256(boot).hexdigest() != 'fbc89950404afd009cfcedf7c9551b329152ed70141e425367daa5e3d4df7506':
    raise ValueError('Unsupported stock bootloader payload')
if len(image) != 16777216 or image[:8] != b'ANDROID!':
    raise ValueError('Expected full diagnostic Android image')
if struct.unpack_from('<I', image, 16)[0]:
    raise ValueError('Only built-in initramfs images are supported')
spec = importlib.util.spec_from_file_location('prepare', (ROOT / 'compatibility-check/support/prepare-diagnostic.py'))
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)
args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
for a, n in [(B, 2097152), (M, 2097152), (D, len(image)), (1073741824, 50331648)]:
    u.mem_map(a, n)
u.mem_write(B, boot)
# Model the initialized v3 vendor-header cache: no vendor image was loaded.
u.mem_write(B + 0xc826c, bytes(4))
u.mem_write(B + 0xc847c, bytes(4))
u.mem_write(D, image)
# ARM global-data and board-info offsets below are from the pinned binary.
gd = M + 8192
bd = M + 12288
argv = M + 16384
n = struct.unpack_from('<I', image, 8)[0]
o = 2048 + (n + 2047) // 2048 * 2048
z = struct.unpack_from('<I', image, 1648)[0]
control = args.initial_tree.read_bytes()
if not 40 <= len(control) <= 262144 or control[:4] != b'\xd0\r\xfe\xed':
    raise ValueError('Invalid initial control-tree fixture')
if struct.unpack_from('>I', control, 4)[0] != len(control):
    raise ValueError('Initial tree size mismatch')
prepare.check_tree(image[o:o + z], args.model)
u.mem_write(M + 1048576, control)
u.mem_write(gd + 84, struct.pack('<I', M + 1048576))
u.mem_write(gd + 104, struct.pack('<I', len(control)))
u.mem_write(gd, struct.pack('<I', bd))
u.mem_write(bd + 64, struct.pack('<II', 4137, 1073742080))
u.mem_write(bd + 72, struct.pack('<II', 1073741824, 536870912))
u.mem_write(argv, struct.pack('<II', M + 20480, M + 20736))
u.mem_write(M + 20480, b'bootm\x00')
u.mem_write(M + 20736, b'51000000\x00')
u.reg_write(UC_ARM_REG_R9, gd)
u.reg_write(UC_ARM_REG_R0, M + 24576)
u.reg_write(UC_ARM_REG_R1, 0)
u.reg_write(UC_ARM_REG_R2, 2)
u.reg_write(UC_ARM_REG_R3, argv)
u.reg_write(UC_ARM_REG_SP, M + 98304)
u.reg_write(UC_ARM_REG_LR, STOP | 1)
env = {'bootargs': 'console=ttyS0,115200 root=/dev/mmcblk0p6 k2_diagnostic_trial=1'}
events = []
last = collections.deque(maxlen=15)
heap = M + 196608

def s(p):
    return bytes(u.mem_read(p, 2048)).split(b'\x00')[0].decode(errors='replace')

def ret(v=0):
    u.reg_write(UC_ARM_REG_R0, v)
    u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

# Library operations and external services are modeled here; other instructions
# execute from the supplied, hash-pinned bootloader, including fdt and bootm.
def handle_environment(addr, a, b):
    global heap
    if addr == B + 0xde08:
        key = s(a)
        value = env.get(key)
        events.append(['get', key])
        if value is None:
            ret()
        else:
            p = heap
            heap += 4096
            u.mem_write(p, str(value).encode() + b'\x00')
            ret(p)
    elif addr == B + 0xde58:
        key = s(a)
        events.append(['gethex', key, b])
        v = env.get(key)
        ret(int(v, 16) if v is not None else b)
    elif addr == B + 0xdb84:
        env[s(a)] = hex(b)[2:]
        events.append(['sethex', s(a), b])
        ret()
    elif addr == B + 0xdb30:
        env[s(a)] = s(b)
        events.append(['set', s(a), s(b)])
        ret()
    else:
        return False
    return True


def handle_memory(addr, a, b, c):
    if addr == B + 0x1000:
        u.mem_write(a, bytes([b & 255]) * c)
        ret(a)
    elif addr in [B + 0x10a0, B + 0x7a084, B + 0x7a24a]:
        if c:
            u.mem_write(a, bytes(u.mem_read(b, c)))
        ret(a)
    elif addr == B + 0x7a0f8:
        ret(0 if bytes(u.mem_read(a, c)) == bytes(u.mem_read(b, c)) else 1)
    elif addr == B + 0x7a132:
        ret(len(s(a)))
    elif addr == B + 0x7a074:
        u.mem_write(a, s(b).encode() + b'\x00')
        ret(a)
    elif addr == B + 0x7a09c:
        u.mem_write(a + len(s(a)), s(b).encode() + b'\x00')
        ret(a)
    else:
        return False
    return True


def hook(uc, addr, size, data):
    global heap
    last.append(hex(addr))
    a, b, c, d = [u.reg_read(r) for r in [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3]]
    if addr in [B + 0xea18, B + 0x12154, B + 0x1418, B + 0x12550, B + 0x1484]:
        events.append(['stage', hex(addr), hex(a), hex(b), hex(c), hex(d)])
    if addr in [STOP, 0x40008000, B + 0xb48, B + 0x79584]:
        events.append(['stop', hex(addr), a, b, c, d])
        u.emu_stop()
    elif handle_environment(addr, a, b) or handle_memory(addr, a, b, c):
        return
    elif addr == B + 0x4628:
        assert s(a) in ('init_boot', 'vendor_boot')
        ret(4294967295)
    elif addr == B + 0x4658:
        assert s(a) == 'boot'
        ret()
    elif addr in [B + 0x7aee8, B + 0x10616, B + 0x10724]:
        events.append(['print', s(a if addr != B + 0x10724 else b)])
        ret()
    elif addr == B + 0x10c34:
        p = heap
        heap += (a + 4095) // 4096 * 4096
        ret(p)
    elif addr in [B + 0xdf9c, B + 0x5e60, B + 0x27d2, B + 0xc6c, B + 0x25cc, B + 0x5444]:
        events.append(['stub', hex(addr)])
        ret()
    elif addr == B + 0x1ffbc:
        events.append(['stub', 'USB transfer ready'])
        ret(1)
    elif addr == B + 0x2434:
        ret(int(args.secure))
    elif addr == B + 0x25da:
        ret(0)

def invalid(uc, access, addr, size, value, data):
    events.append(['invalid', hex(addr), hex(u.reg_read(UC_ARM_REG_PC)), hex(u.reg_read(UC_ARM_REG_LR))])
    return False
watch = {
    0x40008000, 0x43000b48, 0x43000c6c, 0x43001000, 0x430010a0, 0x43001418,
    0x43001484, 0x43002434, 0x430025cc, 0x430025da, 0x430027d2, 0x43004628,
    0x43004658, 0x43005444, 0x43005e60, 0x4300db30, 0x4300db84, 0x4300de08,
    0x4300de58, 0x4300df9c, 0x4300ea18, 0x43010616, 0x43010724, 0x43010c34,
    0x43012154, 0x43012550, 0x4301ffbc, 0x43079584, 0x4307a074, 0x4307a084,
    0x4307a09c, 0x4307a0f8, 0x4307a132, 0x4307a24a, 0x4307aee8, 0x5001fff0,
}
for address in watch:
    u.hook_add(UC_HOOK_CODE, hook, begin=address, end=address)
u.hook_add(UC_HOOK_MEM_INVALID, invalid)
if args.selection != 'none':
    command = [b'fdt', b'addr'] + ([b'-c'] if args.selection == 'control' else []) + [hex(D + o)[2:].encode()]
    for i, value in enumerate(command):
        ptr = M + 32768 + i * 128
        u.mem_write(ptr, value + b'\x00')
        u.mem_write(M + 28672 + i * 4, struct.pack('<I', ptr))
    for reg, value in [(UC_ARM_REG_R0, M + 24576), (UC_ARM_REG_R1, 0), (UC_ARM_REG_R2, len(command)), (UC_ARM_REG_R3, M + 28672), (UC_ARM_REG_SP, M + 98304), (UC_ARM_REG_LR, STOP | 1)]:
        u.reg_write(reg, value)
    u.emu_start(B + 0x6a85, STOP, count=1000000)
    assert u.reg_read(UC_ARM_REG_PC) == STOP and u.reg_read(UC_ARM_REG_R0) == 0
    if args.selection == 'control':
        assert struct.unpack('<I', u.mem_read(gd + 84, 4))[0] == D + o
    for reg, value in [(UC_ARM_REG_R0, M + 24576), (UC_ARM_REG_R1, 0), (UC_ARM_REG_R2, 2), (UC_ARM_REG_R3, argv), (UC_ARM_REG_SP, M + 98304), (UC_ARM_REG_LR, STOP | 1)]:
        u.reg_write(reg, value)
selected = struct.unpack('<I', u.mem_read(gd + 84, 4))[0] == D + o
u.emu_start(B + 0x60a9, STOP, count=50000000)
expected_boundary = B + 0xb48 if args.secure else 0x40008000
result = {'reached_jump_boundary': u.reg_read(UC_ARM_REG_PC) == expected_boundary, 'selected_image_control_tree': selected, 'kernel_payload_copied_correctly': False, 'passed_tree_address_correct': False, 'diagnostic_tree_restrictions_retained': False, 'diagnostic_boot_flags_retained': False, 'entry_arguments_correct': False, 'route': 'secure-monitor' if args.secure else 'direct', 'scope': 'Pinned stock fdt/bootm software instructions; modeled initial control tree, board data, zero-filled RAM, partition absence and external services. Hardware cleanup is stubbed; no secure monitor or Linux execution. This does not prove live initial control-tree contents or hardware compatibility.'}
if result['reached_jump_boundary']:
    addr = u.reg_read(UC_ARM_REG_R2)
    size = struct.unpack('>I', u.mem_read(addr + 4, 4))[0]
    assert 40 <= size <= 262144
    tree = bytes(u.mem_read(addr, size))
    (args.output / 'passed.dtb').write_bytes(tree)
    try:
        prepare.check_tree(tree, args.model)
        result['diagnostic_tree_restrictions_retained'] = True
    except ValueError as error:
        result['tree_validation_error'] = str(error)
    result['kernel_payload_copied_correctly'] = bytes(u.mem_read(0x40008000, n)) == image[2048:2048 + n]
    result['passed_tree_address_correct'] = addr == struct.unpack_from('<Q', image, 1652)[0]
    result['passed_tree_address'] = hex(addr)
    required = {'rdinit=/init', 'init=/k2-diagnostic-no-fallback', 'panic=0'}
    if b'k2_slot_log=1' in image[64:576]:
        required.add('k2_slot_log=1')
    result['diagnostic_boot_flags_retained'] = required <= set(env['bootargs'].split())
    actual = [u.reg_read(r) for r in [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3]]
    result['entry_arguments_correct'] = actual == [0x8000ff04, 0x40008000, addr, 1] if args.secure else actual[:3] == [0, 0x1029, addr]
    result['entry_arguments'] = [hex(u.reg_read(r)) for r in [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3]]
result['emulation_messages'] = [x[1] for x in events if x[0] == 'print']
result['events'] = events
(args.output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps({k: v for k, v in result.items() if k not in ['events', 'emulation_messages']}, indent=2))
raise SystemExit(0 if all((result[k] for k in ['reached_jump_boundary', 'selected_image_control_tree', 'kernel_payload_copied_correctly', 'passed_tree_address_correct', 'diagnostic_tree_restrictions_retained', 'diagnostic_boot_flags_retained', 'entry_arguments_correct'])) else 1)
