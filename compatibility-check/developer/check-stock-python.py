#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Run kernel-test tests with Python freshly extracted from official K2 Plus firmware."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess

ROOT = Path(__file__).resolve().parents[2]
FIRMWARE_SHA256 = 'a5e846f71f89efae219be44c91a7f1f086c7cfed152d6cb4b079652af4d781e1'
ROOTFS_SHA256 = '2ba6f51e5d20dbc67d3f19631536078968eeb15283251258b7276090dff4125f'


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def check(args):
    if sha256(args.firmware_image) != FIRMWARE_SHA256 or sha256(args.rootfs_image) != ROOTFS_SHA256:
        raise ValueError('Expected the pinned official K2 Plus 1.1.8.0 image and rootfs payload')
    output = args.output.resolve()
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    stock = output / 'rootfs'
    with (output / 'extract.log').open('wb') as log:
        subprocess.run(['unsquashfs', '-no-progress', '-d', str(stock), str(args.rootfs_image.resolve()), 'usr', 'lib', 'etc'],
                       check=True, stdout=log, stderr=log)
    command = [str(args.qemu_arm.resolve()), '-L', str(stock),
               '-E', 'PYTHONHOME=' + str(stock / 'usr'), '-E', 'LD_LIBRARY_PATH=/usr/lib:/lib',
               '-E', 'PYTHONDONTWRITEBYTECODE=1', str(stock / 'usr/bin/python3.9')]
    # Descendant runtime checks must also use stock Python, rather than the host interpreter.
    shim = output / 'bin'
    shim.mkdir(mode=0o700)
    (shim / 'python3').write_text('#!/bin/sh\nexec ' + shlex.join(command) + ' "$@"\n')
    (shim / 'python3').chmod(0o700)
    env = dict(os.environ, PATH=str(shim) + ':' + os.environ['PATH'], PYTHONDONTWRITEBYTECODE='1')
    info_source = 'import json,sys,struct;print(json.dumps({"version":sys.version,"pointer_bytes":struct.calcsize("P")}))'
    info = json.loads(subprocess.check_output(command + ['-B', '-c', info_source], env=env))
    with (output / 'tests.log').open('wb') as log:
        tests = subprocess.run(command + ['-B', '-m', 'unittest', 'discover', '-s', 'tests',
                                          '-p', 'test_kernel_test*.py', '-q'], cwd=ROOT, env=env,
                               stdout=log, stderr=log)
    result = {'schema': 1, 'firmware': 'K2 Plus 1.1.8.0', 'firmware_sha256': FIRMWARE_SHA256,
              'rootfs_sha256': ROOTFS_SHA256, 'interpreter': info,
              'tests_passed': tests.returncode == 0,
              'scope': 'Official ARM32 Python and standard library under user emulation; no printer boot or hardware validation.'}
    (output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    return tests.returncode


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--firmware-image', type=Path, required=True)
    parser.add_argument('--rootfs-image', type=Path, required=True)
    parser.add_argument('--qemu-arm', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        return check(args)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, 'Stock Python check failed: ' + str(error) + '\n')


if __name__ == '__main__':
    raise SystemExit(main())
