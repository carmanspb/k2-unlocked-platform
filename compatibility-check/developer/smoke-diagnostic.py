#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Smoke-test diagnostic userspace in an ARM virt VM with no attached disks."""
import argparse
import hashlib
import http.client
import json
from pathlib import Path
import subprocess
import socket
import time
import urllib.error
import urllib.request


def smoke(args):
    artifacts = args.image.resolve()
    manifest = json.loads((artifacts / 'manifest.json').read_text())
    if manifest.get('initramfs') != 'built-in':
        raise ValueError('Smoke test requires a self-contained diagnostic kernel')
    if hashlib.sha256((artifacts / 'zImage').read_bytes()).hexdigest() != manifest['files']['zImage']:
        raise ValueError('Diagnostic kernel checksum mismatch')
    if args.port < 1024 or args.port > 65535:
        raise ValueError('Select an unprivileged loopback port')
    with socket.socket() as reserved:
        reserved.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        reserved.bind(('127.0.0.1', args.port))
    # The virt machine has PL011, so ttyS0 deliberately has no console driver.
    console = 'ttyS0' if args.unavailable_console else 'ttyAMA0'
    command = [args.qemu, '-M', 'virt', '-cpu', 'cortex-a7', '-smp', '2', '-m', '512',
               '-nodefaults', '-display', 'none', '-monitor', 'none', '-serial', 'stdio',
               '-no-reboot', '-kernel', str(artifacts / 'zImage'),
               '-append', f'console={console} rdinit=/init panic=0',
               '-netdev', f'user,id=n0,restrict=on,hostfwd=tcp:127.0.0.1:{args.port}-:8080',
               '-device', 'virtio-net-device,netdev=n0']
    args.log.parent.mkdir(parents=True, exist_ok=True)
    base = f'http://127.0.0.1:{args.port}/'
    with args.log.open('wb') as log:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 60
            while True:
                if process.poll() is not None:
                    raise RuntimeError('ARM VM exited before serving its report; inspect its local log')
                try:
                    with urllib.request.urlopen(base + 'progress.log', timeout=1) as response:
                        progress = response.read().decode()
                    if 'diagnostic-startup-complete' in progress:
                        break
                except (OSError, urllib.error.URLError):
                    pass
                if time.monotonic() > deadline:
                    raise RuntimeError('Timed out waiting for the diagnostic report')
                time.sleep(0.25)
            with urllib.request.urlopen(base + 'kernel.txt', timeout=3) as response:
                version = response.read().decode().strip()
            if not version.endswith('-k2-unlocked-diagnostic'):
                raise ValueError('Unexpected guest kernel version')
            if 'wired-address-configured' not in progress:
                time.sleep(2)
                with urllib.request.urlopen(base + 'progress.log', timeout=3) as response:
                    progress = response.read().decode()
            if 'wired-address-configured' not in progress:
                raise ValueError('Guest DHCP did not complete')
            for path in ('/../private/dmesg.txt', '/%2e%2e/private/dmesg.txt', '/init', '/dhcp', '/startup.log', '/../startup.log', '/%2e%2e/startup.log'):
                connection = http.client.HTTPConnection('127.0.0.1', args.port, timeout=3)
                try:
                    connection.request('GET', path)
                    response = connection.getresponse()
                    response.read()
                    if response.status not in (400, 403, 404):
                        raise ValueError('Report server exposed a non-report path')
                finally:
                    connection.close()
            if process.poll() is not None:
                raise RuntimeError('ARM VM exited during report verification')
            print(json.dumps({'kernel': version, 'vm_boot': True, 'dhcp': True,
                              'report_http': True, 'private_paths_blocked': True,
                              'unavailable_console': args.unavailable_console,
                              'hardware_compatibility_tested': False}))
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--qemu', default='qemu-system-arm')
    parser.add_argument('--port', type=int, default=18080)
    parser.add_argument('--unavailable-console', action='store_true',
                        help='Require report startup without a usable serial console in the VM')
    parser.add_argument('--log', type=Path, required=True)
    args = parser.parse_args()
    try:
        smoke(args)
    except (ValueError, OSError, RuntimeError) as error:
        parser.exit(1, f'Smoke test failed: {error}\n')
