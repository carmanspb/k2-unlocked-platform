# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Pack the stock Android v2 boot container used by the K2 bootloader."""
import hashlib
import struct

LIMIT = 16 * 1024 * 1024
PAGE = 2048
FDT_FIXUP_PADDING = 8192
BOOTLOADER_FDT_ADDRESS = 0x42800000


def pad_bootloader_tree(dtb):
    """Reserve space for the stock bootloader's in-place FDT fixups."""
    if len(dtb) < 40 or dtb[:4] != b'\xd0\x0d\xfe\xed':
        raise ValueError('Invalid bootloader device tree')
    if struct.unpack_from('>I', dtb, 4)[0] != len(dtb):
        raise ValueError('Device-tree size mismatch')
    padded = bytearray(dtb + bytes(FDT_FIXUP_PADDING))
    struct.pack_into('>I', padded, 4, len(padded))
    return bytes(padded)


def checked_command_line(value):
    if (not isinstance(value, str) or not value or not value.isascii() or
            any(ord(char) < 32 or ord(char) > 126 for char in value) or len(value) > 511):
        raise ValueError('Boot command line must fit the printable ASCII header field')
    return value


def android_boot_image(kernel, dtb, name, command_line):
    def align(data):
        return data + b'\0' * (-len(data) % PAGE)
    if not kernel or len(dtb) < 40 or dtb[:4] != b'\xd0\x0d\xfe\xed':
        raise ValueError('Missing kernel or valid device tree')
    # Keep the stock v2 layout. At 0x41800000, larger diagnostic images can
    # overwrite this tree while relocating compressed input. Keep it above
    # that observed workspace, below stock bootloader input at 0x43000000.
    # Stock bootm copies this header address into load_dtb_addr.
    # The initramfs remains built into the kernel; external ramdisk/DTBO are empty.
    digest = hashlib.sha1()
    for payload in (kernel, b'', b'', b'', dtb):
        digest.update(payload)
        digest.update(struct.pack('<I', len(payload)))
    name = name.encode('ascii').ljust(16, b'\0')
    header = b'ANDROID!' + struct.pack('<10I', len(kernel), 0x40008000, 0,
               0x41000000, 0, 0x40f00000, 0x40000100, PAGE, 2, 0)
    checked_command_line(command_line)
    header += name + command_line.encode().ljust(512, b'\0') + digest.digest().ljust(32, b'\0')
    header += b'\0' * 1024  # extra_cmdline
    header += struct.pack('<IQIIQ', 0, 0, 1660, len(dtb), BOOTLOADER_FDT_ADDRESS)
    assert len(header) == 1660
    image = align(header) + align(kernel) + align(dtb)
    if len(image) > LIMIT:
        raise ValueError('Boot image exceeds the 16 MiB kernel slot')
    return image.ljust(LIMIT, b'\0')


def append_linux_tree(kernel, dtb):
    """Place the diagnostic tree exactly where ARM's appended-DTB path expects it."""
    if len(kernel) < 48:
        raise ValueError('Truncated ARM zImage')
    magic, start, end = struct.unpack_from('<III', kernel, 36)
    if magic != 0x016f2818 or start != 0 or end != len(kernel):
        raise ValueError('ARM zImage boundary does not match appended-DTB placement')
    return kernel + dtb
