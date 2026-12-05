#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check appended-tree arguments through decompression on QEMU virt only."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import struct
import time


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def verify_appended_inputs(args):
    root = Path(__file__).resolve().parents[2]
    prepare = load('prepare', root / 'compatibility-check/support/prepare-diagnostic.py')
    slotlog = load('slotlog', root / 'compatibility-check/developer/slot-log.py')
    manifest = json.loads((args.image / 'manifest.json').read_text())
    if (manifest['linux_device_tree'] != 'appended-diagnostic-tree' or
            manifest['slot_log_flag_source'] != 'appended-chosen-and-header'):
        raise ValueError('Expected an armed appended-tree diagnostic package')
    files = {}
    for name in ('boot.img', 'zImage', 'kernel.config', manifest['model'] + '.dtb'):
        files[name] = (args.image / name).read_bytes()
        if hashlib.sha256(files[name]).hexdigest() != manifest['files'][name]:
            raise ValueError('Artifact checksum mismatch: ' + name)
    prepare.check_config(files['kernel.config'])
    tree = files[manifest['model'] + '.dtb']
    prepare.check_tree(tree, manifest['model'])
    if prepare.appended_slot_log_tree(tree) != tree:
        raise ValueError('Packaged appended tree lacks the explicit snapshot flag')
    slotlog.validate_guard(files['boot.img'])
    size = struct.unpack_from('<I', files['boot.img'], 8)[0]
    if files['boot.img'][2048:2048 + size] != prepare.append_linux_tree(files['zImage'], tree):
        raise ValueError('Packaged kernel payload does not contain the checked appended tree')
    return prepare, files


def smoke(args):
    prepare, files = verify_appended_inputs(args)
    out = args.output.resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    kernel = out / 'zImage'
    kernel.write_bytes(files['zImage'])
    virt = out / 'virt.dtb'
    common = [args.qemu, '-M', 'virt', '-cpu', 'cortex-a7', '-smp', '2', '-m', '512',
              '-nodefaults', '-display', 'none', '-monitor', 'none', '-no-reboot']
    dump = common.copy()
    dump[dump.index('virt')] = f'virt,dumpdtb={virt}'
    subprocess.run(dump + ['-kernel', str(kernel), '-append',
                          'console=ttyAMA0 rdinit=/init init=/k2-diagnostic-no-fallback '
                          'panic=0 k2_appended_handoff_probe=1'],
                   check=True, capture_output=True, timeout=15)
    # Substitute only the hardware description so this test can run on virt.
    payload = out / 'virt-appended-payload.bin'
    payload.write_bytes(prepare.append_linux_tree(
        files['zImage'], prepare.appended_slot_log_tree(virt.read_bytes())))
    console = out / 'console.log'
    with console.open('wb') as stream:
        process = subprocess.Popen(common + ['-serial', 'stdio', '-kernel', str(payload),
                                            '-append', 'console=ttyAMA0 k2_wrong_passed_probe=1'],
                                   stdout=stream, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 20
            while process.poll() is None and time.monotonic() < deadline:
                if b'diagnostic-startup-complete' in console.read_bytes():
                    break
                time.sleep(0.1)
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    log = console.read_bytes()
    result = {'diagnostic_startup_complete': b'diagnostic-startup-complete' in log,
              'appended_marker_retained': b'k2_appended_handoff_probe=1' in log,
              'snapshot_flag_retained': b'k2_slot_log=1' in log,
              'conflicting_passed_marker_ignored': b'k2_wrong_passed_probe=1' not in log,
              'scope': 'Packaged kernel/userspace with substituted QEMU virt hardware tree; '
                       'not T113 hardware or stock bootloader qualification'}
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    return all(value for key, value in result.items() if key != 'scope')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--qemu', default='qemu-system-arm')
    raise SystemExit(0 if smoke(parser.parse_args()) else 1)
