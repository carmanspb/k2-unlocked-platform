#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Prepare an offline Base K2 normal-boot handoff proof, never install it.

The shared Linux payload is unchanged. Only the Android bootloader-facing
device tree is selected from the already embedded Base tree. Stock bootm adds
its ordinary slot arguments; it does not need a persistent environment change.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'shared'))
import boot_image
import device_tree


def digest(data):
    return hashlib.sha256(data).hexdigest()


def properties(tree):
    return {(path, name): bytes.fromhex(value)
            for path, name, value in device_tree.tree_description(tree)['properties']}


def image_parts(image):
    """Accept only the existing canonical stock v2 shared boot container."""
    if len(image) != boot_image.LIMIT or image[:8] != b'ANDROID!':
        raise ValueError('Expected one complete 16 MiB Android boot image')
    size, = struct.unpack_from('<I', image, 8)
    outer_size, = struct.unpack_from('<I', image, 1648)
    outer_start = boot_image.PAGE + ((size + boot_image.PAGE - 1) // boot_image.PAGE) * boot_image.PAGE
    if size < 48 or outer_size < 40 or outer_start + outer_size > len(image):
        raise ValueError('Invalid boot image payload bounds')
    payload = image[boot_image.PAGE:boot_image.PAGE + size]
    outer = image[outer_start:outer_start + outer_size]
    name = image[48:64].split(b'\0', 1)[0].decode('ascii')
    args = image[64:576].split(b'\0', 1)[0].decode('ascii')
    # Exact normal shared header from kernel/build/build-kernel.py.
    if name != 'k2-unlocked' or args != 'console=ttyS0,115200 rootwait init=/sbin/init':
        raise ValueError('Expected the normal shared kernel header, not a trial image')
    # The existing builder validates every header field, SHA1 payload digest,
    # alignment, zero padding and load address by exact round trip.
    if boot_image.android_boot_image(payload, outer, name, args) != image:
        raise ValueError('Boot container does not match the canonical builder')
    magic, start, end = struct.unpack_from('<III', payload, 36)
    if magic != 0x016f2818 or start != 0 or not 48 <= end < len(payload):
        raise ValueError('Invalid ARM appended-tree boundary')
    appended = payload[end:]
    device_tree.tree_description(appended)
    device_tree.tree_description(outer)
    return payload, appended, outer, name, args


def base_normal_boot(image, expected_sha256, factory_model):
    """Derive a Base-only boot envelope from reviewed shared image bytes.

    This argument must come from an independently verified factory identity;
    an LCD selector or shared Pro/Base board is not an identity.
    """
    if factory_model != 'F021':
        raise ValueError('Only explicit factory identity F021 enables this offline proof')
    if not re.fullmatch('[a-f0-9]{64}', expected_sha256) or digest(image) != expected_sha256:
        raise ValueError('Shared kernel image differs from its reviewed checksum')
    payload, appended, outer, name, args = image_parts(image)
    if outer != boot_image.pad_bootloader_tree(appended):
        raise ValueError('Source bootloader-facing tree differs from the shared appended tree')
    shared = properties(appended)
    if shared.get(('/', 'compatible')) != b'creality,k2plus\0allwinner,sun8i-t113s\0':
        raise ValueError('Expected the existing canonical shared Plus root')
    try:
        base = shared['/', 'creality,k2-dtb']
        pro = shared['/', 'creality,k2pro-dtb']
    except KeyError as exc:
        raise ValueError('Shared image has no embedded Base or Pro tree') from exc
    base_props, pro_props = properties(base), properties(pro)
    if (base_props.get(('/', 'compatible')) != b'creality,k2\0allwinner,sun8i-t113s\0'
            or base_props.get(('/', 'model')) != b'Creality K2\0'
            or pro_props.get(('/', 'compatible')) != b'creality,k2pro\0allwinner,sun8i-t113s\0'
            or any(('/', key) in base_props for key in ('creality,k2-dtb', 'creality,k2pro-dtb'))):
        raise ValueError('Invalid embedded Base/Pro identity')
    # The existing compiled shared audit requires the Base and Pro trees to
    # differ only in their root identity. Recheck that invariant independently.
    expected = {**pro_props, ('/', 'model'): b'Creality K2\0',
                ('/', 'compatible'): b'creality,k2\0allwinner,sun8i-t113s\0'}
    if base_props != expected:
        raise ValueError('Embedded Base wiring differs from the shared DSI board')
    result = boot_image.android_boot_image(payload, boot_image.pad_bootloader_tree(base), name, args)
    selected_payload, selected_appended, selected_outer, _, _ = image_parts(result)
    if (selected_payload != payload or selected_appended != appended or
            selected_outer != boot_image.pad_bootloader_tree(base)):
        raise ValueError('Unexpected change outside the bootloader-facing tree')
    receipt = {'factory_model': factory_model, 'source_image_sha256': expected_sha256,
               'derived_image_sha256': digest(result), 'kernel_payload_sha256': digest(payload),
               'bootloader_dtb_sha256': digest(selected_outer),
               'model': 'Creality K2', 'qualification': 'offline-normal-boot-proof-only'}
    return result, receipt


def read_image(path):
    if not path.is_file():
        raise ValueError('Source must be a regular offline image file')
    with path.open('rb') as stream:
        return stream.read(boot_image.LIMIT + 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path, help='reviewed shared kernel image')
    parser.add_argument('output', type=Path, help='new proof image file, never a printer device')
    parser.add_argument('--expected-sha256', required=True, help='exact shared source image checksum')
    parser.add_argument('--factory-model', required=True, choices=('F021',),
                        help='independently verified factory model; not an inferred panel identity')
    args = parser.parse_args()
    if any(args.output.resolve().is_relative_to(Path(root)) for root in ('/dev', '/proc', '/sys')):
        raise ValueError('Output must be a new offline image file')
    result, receipt = base_normal_boot(read_image(args.image), args.expected_sha256, args.factory_model)
    with args.output.open('xb') as stream:
        stream.write(result)
    print(json.dumps(receipt, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
