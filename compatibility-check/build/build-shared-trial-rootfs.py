#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Build a restricted read-only compatibility rootfs for the shared kernel."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
APPLETS = ('cat', 'dmesg', 'grep', 'head', 'ifconfig', 'mkdir', 'mount', 'modprobe', 'reboot', 'setsid', 'sh', 'sleep', 'timeout', 'tr', 'uname', 'wc')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def populate_trial_tree(tree, busybox, release, init):
    for directory in ('bin', 'dev', 'etc', 'persist', 'proc', 'run', 'sbin', 'sys'):
        (tree / directory).mkdir()
    (tree / 'bin/busybox').write_bytes(busybox)
    (tree / 'bin/busybox').chmod(0o755)
    for applet in APPLETS:
        (tree / 'bin' / applet).symlink_to('busybox')
    (tree / 'etc/kernel-release').write_text(release + '\n')
    (tree / 'sbin/init').write_bytes(init.read_bytes())
    (tree / 'sbin/init').chmod(0o755)
    display = HERE.parent / 'runtime/shared-trial/display-evidence'
    (tree / 'bin/k2-display-evidence').write_bytes(display.read_bytes())
    (tree / 'bin/k2-display-evidence').chmod(0o755)


def install_wifi(tree, kernel, release, cc, prepare):
    wifi_modules = runpy.run_path(str(HERE / 'wifi-modules.py'))['install'](tree, kernel, release)
    (tree / 'sbin/modprobe').symlink_to('../bin/busybox')
    wifi = HERE.parent / 'runtime/shared-trial/wifi-check'
    (tree / 'bin/k2-wifi-check').write_bytes(wifi.read_bytes())
    (tree / 'bin/k2-wifi-check').chmod(0o755)
    firmware_helper = HERE.parent / 'runtime/shared-trial/wifi-firmware.c'
    firmware_binary = tree / 'bin/k2-wifi-firmware'
    subprocess.run([cc, '-static', '-O2', '-Wall', '-Wextra', '-Werror', '-s',
                    '-o', str(firmware_binary), str(firmware_helper)], check=True)
    prepare['check_static_arm'](firmware_binary.read_bytes())
    return wifi_modules


def install_pin_evidence(tree, output, cc, prepare):
    source = HERE.parent / 'runtime/shared-trial/pin-evidence.c'
    binary = tree / 'bin/k2-pin-evidence'
    subprocess.run([cc, '-static', '-O2', '-Wall', '-Wextra', '-Werror', '-s',
                    '-o', str(binary), str(source)], check=True)
    prepare['check_static_arm'](binary.read_bytes())
    (output / 'k2-pin-evidence').write_bytes(binary.read_bytes())
    return digest(binary)


def install_usb_irq_evidence(tree, cc, prepare):
    source = HERE.parent / 'runtime/shared-trial/usb-irq-evidence.c'
    binary = tree / 'bin/k2-usb-irq-evidence'
    subprocess.run([cc, '-static', '-O2', '-Wall', '-Wextra', '-Werror', '-s',
                    '-o', str(binary), str(source)], check=True)
    prepare['check_static_arm'](binary.read_bytes())
    return digest(source)


def build(kernel, userspace, output, cc='arm-linux-gnueabihf-gcc'):
    release_builder = runpy.run_path(str(HERE / 'release-package.py'))
    _, _, kernel_digest, release = release_builder['read_shared_kernel'](kernel)
    manifest = json.loads((userspace / 'manifest.json').read_text())
    prepare = runpy.run_path(str(HERE.parent / 'support/prepare-diagnostic.py'))
    if manifest.get('contains_printer_identity') is not False or not set(APPLETS) <= set(manifest['applets']):
        raise ValueError('Use the generic diagnostic BusyBox with the required applets')
    busybox = prepare['checked_file'](userspace, manifest, 'busybox')
    prepare['check_static_arm'](busybox)
    init = HERE.parent / 'runtime/shared-trial/init'
    output.mkdir(parents=True, exist_ok=False)
    image = output / 'rootfs.squashfs'
    logger = HERE.parent / 'runtime/diagnostic/persist.c'
    slot_writer = HERE.parent / 'runtime/diagnostic/root-slot-evidence.c'
    with tempfile.TemporaryDirectory(prefix='shared-trial-') as temporary:
        tree = Path(temporary)
        populate_trial_tree(tree, busybox, release, init)
        wifi_modules = install_wifi(tree, kernel, release, cc, prepare)
        pin_digest = install_pin_evidence(tree, output, cc, prepare)
        usb_irq_digest = install_usb_irq_evidence(tree, cc, prepare)
        logger_binary = tree / 'bin/k2-persist'
        subprocess.run([cc, '-static', '-O2', '-s', '-o', str(logger_binary), str(logger)], check=True)
        prepare['check_static_arm'](logger_binary.read_bytes())
        slot_binary = tree / 'bin/k2-root-evidence'
        subprocess.run([cc, '-static', '-O2', '-Wall', '-Wextra', '-Werror', '-s',
                        '-o', str(slot_binary), str(slot_writer)], check=True)
        prepare['check_static_arm'](slot_binary.read_bytes())
        screen = runpy.run_path(str(HERE.parent / 'support/screen-assets.py'))
        common = runpy.run_path(str(HERE.parent / 'support/minimal-rootfs-common.py'))
        screen['install'](tree, SimpleNamespace(safe_target=common['safe_target']))
        splash = tree / 'bin/k2-splash'
        peripherals = HERE.parent / 'runtime/diagnostic/peripherals.c'
        subprocess.run([cc, '-static', '-O2', '-s', '-DK2_SPLASH_ONLY', '-o', str(splash), str(peripherals)],
                       check=True)
        prepare['check_static_arm'](splash.read_bytes())
        splash_record = {'renderer_sha256': digest(splash),
                         'artwork_sha256': digest(tree / 'usr/share/k2-unlocked/kernel-test/splash.rgb')}
        subprocess.run(['mksquashfs', str(tree), str(image), '-noappend', '-all-root',
                        '-no-xattrs', '-no-progress', '-comp', 'gzip', '-processors', '2',
                        '-mkfs-time', '0', '-all-time', '0'], check=True)
    record = {'schema': 1, 'profile': 'shared-compatibility', 'bundle_layout': 1, 'kernel_release': release,
              'kernel_sha256': kernel_digest, 'splash': splash_record, 'wifi_modules': wifi_modules,
              'slot_evidence_source_sha256': digest(slot_writer), 'peripherals_sha256': digest(peripherals),
              'init_sha256': digest(init), 'usb_irq_source_sha256': usb_irq_digest,
              'logger_source_sha256': digest(logger), 'busybox_sha256': manifest['files']['busybox'],
              'files': {'rootfs.squashfs': digest(image), 'k2-pin-evidence': pin_digest}}
    (output / 'manifest.json').write_text(json.dumps(record, indent=2) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('kernel', 'userspace', 'output'):
        parser.add_argument('--' + option, required=True, type=Path)
    parser.add_argument('--cc', default='arm-linux-gnueabihf-gcc')
    args = parser.parse_args()
    try:
        build(args.kernel, args.userspace, args.output, args.cc)
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'Trial rootfs build failed: {error}\n')
