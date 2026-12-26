#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Prepare an offline Plus rootfsB boot image; never installs or boots it."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct

ROOT = Path(__file__).resolve().parents[2]


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


prepare = module('prepare_diagnostic', 'compatibility-check/support/prepare-diagnostic.py')
common = module('minimal_rootfs_common', 'compatibility-check/support/minimal-rootfs-common.py')
policy = module('minimal_kernel_profile', 'kernel/validate/minimal-kernel-profile.py')
reader = module('wireless_diagnostic', 'compatibility-check/developer/wireless-diagnostic.py')
private_profile = module('minimal_private_profile', 'compatibility-check/developer/minimal-private-profile.py')
pair_image = module('paired_image', 'shared/pair_image.py')
COMMAND_LINE = pair_image.COMMAND_LINE


def tree_with_root(data):
    """Change only /chosen/bootargs, using identical header and appended args."""
    _, before, _ = reader.tree_properties(data)
    result = prepare.appended_slot_log_tree(data, kernel_test=True, command_line=COMMAND_LINE)
    _, after, _ = reader.tree_properties(result)
    key = ('/chosen', 'bootargs')
    if after.get(key) != COMMAND_LINE.encode() + b'\0':
        raise ValueError('Appended root command line does not match the header')
    if {k: v for k, v in before.items() if k != key} != {k: v for k, v in after.items() if k != key}:
        raise ValueError('Root selection changed other device-tree properties')
    return result


def verify_sources(args, km, rm):
    for key, name in (('trial_source_sha256', 'compatibility-check/runtime/minimal-linux/trial'),
                      ('network_source_sha256', 'compatibility-check/runtime/minimal-linux/network'),
                      ('dhcp_source_sha256', 'compatibility-check/runtime/minimal-linux/dhcp'),
                      ('slot_logger_source_sha256', 'compatibility-check/runtime/diagnostic/slotlog.c'),
                      ('builder_source_sha256', 'compatibility-check/developer/prepare-minimal-rootfs.py'),
                      ('extraction_source_sha256', 'compatibility-check/support/minimal-rootfs-common.py')):
        if rm.get(key) != hashlib.sha256((ROOT / name).read_bytes()).hexdigest():
            raise ValueError('Reassemble the rootfs: source changed: ' + name)
    for name in ('zImage', 'kernel.config', 'k2-plus.dtb', 'modules.tar'):
        common.checked(args.kernel, km, name)
    for name in ('rootfs.squashfs', 'rootfs.tar'):
        common.checked(args.rootfs, rm, name, nested=True)


def verify_pair_inputs(args, km, rm):
    kernel = (args.kernel / 'zImage').read_bytes()
    config = (args.kernel / 'kernel.config').read_bytes()
    if prepare.embedded_config(kernel) != config:
        raise ValueError('Kernel embedded configuration differs from its manifest input')
    release = policy.manifest_kernel_release(km)
    policy.check_config(config.decode(), prepare, release.removeprefix(km['linux']))
    if policy.manifest_kernel_release(rm) != release:
        raise ValueError('Rootfs startup expects a different kernel release')
    if (rm.get('kernel_sha256') != km['files']['zImage'] or
            rm.get('modules_sha256') != km['files']['modules.tar']):
        raise ValueError('Rootfs modules do not match the selected kernel')
    image = (args.rootfs / 'rootfs.squashfs').read_bytes()
    if (not 96 <= len(image) <= 300 * 1024 * 1024 or image[:4] != b'hsqs' or
            struct.unpack_from('<2H', image, 28) != (4, 0) or
            not 96 <= struct.unpack_from('<Q', image, 40)[0] <= len(image)):
        raise ValueError('Expected a fitting SquashFS v4 rootfs')
    tree = (args.kernel / 'k2-plus.dtb').read_bytes()
    peripherals = policy.peripheral_enabled(config.decode())
    if km.get('diagnostic_peripherals', False) is not peripherals:
        raise ValueError('Kernel peripheral metadata differs from its embedded configuration')
    if peripherals and (rm.get('diagnostic_peripherals') is not True or
            rm.get('peripheral_source_sha256') != hashlib.sha256(
                (ROOT / 'compatibility-check/runtime/diagnostic/peripherals.c').read_bytes()).hexdigest()):
        raise ValueError('Reassemble the peripheral rootfs: helper source or profile differs')
    if peripherals and rm.get('hardware_check_source_sha256') != hashlib.sha256(
            (ROOT / 'compatibility-check/runtime/minimal-linux/hardware-check').read_bytes()).hexdigest():
        raise ValueError('Reassemble the peripheral rootfs: hardware-check source differs')
    if peripherals and rm.get('ethernet_check_source_sha256') != hashlib.sha256(
            (ROOT / 'compatibility-check/runtime/minimal-linux/ethernet-check').read_bytes()).hexdigest():
        raise ValueError('Reassemble the peripheral rootfs: ethernet-check source differs')
    if peripherals:
        screen = module('screen_assets', 'compatibility-check/support/screen-assets.py')
        if rm.get('screen_asset_inputs') != {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                                           for name in screen.INPUTS}:
            raise ValueError('Reassemble the peripheral rootfs: splash or renderer source differs')
    prepare.check_tree(tree, 'k2-plus', usb_host=True, peripheral_drivers=peripherals)
    tree = tree_with_root(tree)
    prepare.check_tree(tree, 'k2-plus', usb_host=True, peripheral_drivers=peripherals)
    combined = prepare.append_linux_tree(kernel, tree)
    boot = prepare.boot_image(combined, prepare.pad_bootloader_tree(tree), 'k2-plus',
                              command_line=COMMAND_LINE)
    pair_image.validate(boot)
    return kernel, config, release, image, tree, peripherals, combined, boot


def build(args):
    km = json.loads((args.kernel / 'manifest.json').read_text())
    rm = json.loads((args.rootfs / 'manifest.json').read_text())
    if (km.get('model') != 'k2-plus' or km.get('profile') != 'minimal-ssh' or
            km.get('linux') != '6.18.66' or rm.get('profile') != 'k2-minimal-trial'):
        raise ValueError('Expected the matching Plus minimal kernel and assembled trial rootfs')
    private = rm.get('contains_printer_identity') is True
    if km.get('contains_printer_identity') is not False or type(rm.get('contains_printer_identity')) is not bool:
        raise ValueError('Generic boot assembly refuses private inputs')
    if private:
        if not getattr(args, 'allow_private', False) or rm.get('distributable') is not False or rm.get('contains_credentials') is not True:
            raise ValueError('Private rootfs requires explicit --allow-private and non-distributable metadata')
        private_profile.private_output(args.output)
    elif rm.get('contains_credentials', False) is not False or rm.get('distributable', True) is not True:
        raise ValueError('Generic rootfs cannot carry private credential metadata')
    verify_sources(args, km, rm)
    kernel, config, release, image, tree, peripherals, combined, boot = verify_pair_inputs(args, km, rm)
    output = args.output.resolve()
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    files = {'boot.img': boot, 'zImage': kernel, 'k2-plus.dtb': tree,
             'zImage-dtb': combined, 'kernel.config': config}
    for name, data in files.items():
        (output / name).write_bytes(data)
    result = {'schema': 1, 'model': 'k2-plus', 'profile': 'minimal-paired-boot',
              'diagnostic_peripherals': peripherals,
              'linux': km['linux'], 'module_release': release, 'inactive_slot': 'B', 'root_device': '/dev/mmcblk0p7',
              'contains_printer_identity': private, 'contains_credentials': private, 'distributable': not private,
              'installable': False, 'hardware_qualified': False,
              'command_line': COMMAND_LINE, 'rootfs_sha256': rm['artifacts']['rootfs.squashfs']['sha256'],
              'inputs': {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                         for name in ('compatibility-check/developer/prepare-minimal-boot.py', 'compatibility-check/support/prepare-diagnostic.py',
                                      'kernel/validate/minimal-kernel-profile.py', 'compatibility-check/support/minimal-rootfs-common.py',
                                      'compatibility-check/developer/wireless-diagnostic.py', 'shared/pair_image.py',
                                      'shared/baseline.py', 'shared/device_tree.py')},
              'files': {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
              'scope': 'Offline boot layout only. Requires kernel-test paired boot/recovery qualification; A-default Plus only.'}
    (output / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n')
    print('Prepared offline paired image; installation and boot remain blocked.')


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel', 'rootfs', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--allow-private', action='store_true', help='Prepare a non-distributable private rootfs pair outside Git')
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, 'Minimal boot preparation failed: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
