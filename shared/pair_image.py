# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Pure paired-image format guards. No printer I/O, writes or boot requests."""
import hashlib
import importlib.util
from pathlib import Path
import re
import struct

spec = importlib.util.spec_from_file_location('paired_image_baseline', Path(__file__).with_name('baseline.py'))
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)

COMMAND_LINE = ('console=ttyS0,115200 root=/dev/mmcblk0p7 rootfstype=squashfs ro '
                'init=/usr/sbin/k2-minimal-init rootwait panic=0 clk_ignore_unused pd_ignore_unused '
                'regulator_ignore_unused k2_slot_log=1 k2_kernel_test=1 k2_minimal_trial=1')
SIZE = 16 * 1024 * 1024
LOG_OFFSET = 14 * 1024 * 1024
PAGE = 2048
LEGACY_KERNEL_RELEASE = '6.18.66-k2-unlocked-minimal'


def valid_kernel_release(value):
    return isinstance(value, str) and len(value) <= 64 and (
        value == LEGACY_KERNEL_RELEASE or re.fullmatch(
            r'6\.18\.66-k2unlocked-(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}'
            r'(?:-(?:alpha|beta|rc)\.[1-9][0-9]*)?-test', value) is not None)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate(image, *, command_line=COMMAND_LINE):
    """Require a Plus B-root image with identical header/appended/passed arguments.

    This checks format and root selection only. Callers must separately verify
    manifest hashes, the qualified kernel/tree, unused log guard, same-printer
    layout, backups and recovery before allowing any staging or boot.
    """
    require(len(image) == SIZE and image[:8] == b'ANDROID!', 'Expected a complete paired Android boot image')
    fields = struct.unpack_from('<10I', image, 8)
    length = fields[0]
    require(fields[1:] == (0x40008000, 0, 0x41000000, 0, 0x40f00000, 0x40000100, PAGE, 2, 0),
            'Unexpected paired entry/header or external ramdisk')
    require(48 < length < LOG_OFFSET - PAGE, 'Paired kernel payload exceeds its bounded region')
    require(image[64:576] == command_line.encode().ljust(512, b'\0') and not any(image[608:1632]),
            'Paired header must select exactly the read-only inactive root')
    dtbo_size, dtbo_offset, header_size, tree_size, tree_address = struct.unpack_from('<IQIIQ', image, 1632)
    require((dtbo_size, dtbo_offset, header_size, tree_address) == (0, 0, 1660, 0x42800000) and
            40 <= tree_size <= 128 * 1024 and not any(image[1660:PAGE]), 'Unexpected paired separate-tree layout')
    payload = image[PAGE:PAGE + length]
    magic, start, end = struct.unpack_from('<III', payload, 36)
    require(magic == 0x016f2818 and start == 0 and 48 <= end < len(payload), 'Missing exact ARM zImage/appended-tree boundary')
    appended = payload[end:]
    first = baseline.tree_description(appended)
    tree_offset = PAGE + ((length + PAGE - 1) // PAGE) * PAGE
    tree_end = tree_offset + tree_size
    require(tree_end <= LOG_OFFSET and not any(image[PAGE + length:tree_offset]), 'Paired tree overlaps logs or has extra payload padding')
    separate = image[tree_offset:tree_end]
    second = baseline.tree_description(separate)
    require(first == second, 'Appended and passed hardware trees differ')
    properties = {(path, name): bytes.fromhex(value) for path, name, value in first['properties']}
    require(properties.get(('/chosen', 'bootargs')) == command_line.encode() + b'\0',
            'Appended tree must select exactly the read-only inactive root')
    require(b'creality,k2plus' in properties.get(('/', 'compatible'), b'').split(b'\0'), 'Paired tree is not for the Plus')
    require(not any(image[tree_end:LOG_OFFSET]), 'Unexpected data between paired payload and log window')
    digest = hashlib.sha1()
    for data in (payload, b'', b'', b'', separate):
        digest.update(data)
        digest.update(struct.pack('<I', len(data)))
    require(image[576:608] == digest.digest().ljust(32, b'\0'), 'Paired Android payload digest differs')
    return {'root_device': '/dev/mmcblk0p7', 'inactive_slot': 'B',
            'zimage_sha256': hashlib.sha256(payload[:end]).hexdigest(),
            'appended_tree_sha256': hashlib.sha256(appended).hexdigest(), 'kernel_payload_bytes': length}
