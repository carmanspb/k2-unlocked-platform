#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check the read-only RTC reporter under ARM BusyBox with synthetic sysfs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]


def smoke(args):
    binary = (args.userspace / 'busybox').read_bytes()
    manifest = json.loads((args.userspace / 'manifest.json').read_text())
    source = (ROOT / 'compatibility-check/runtime/diagnostic/init').read_text()
    if (hashlib.sha256(binary).hexdigest() != manifest['files']['busybox'] or
            hashlib.sha256(source.encode()).hexdigest() != manifest['init_sha256']):
        raise ValueError('Rebuild userspace before checking the RTC reporter')
    start = source.index('# Read only RTC time;')
    end = source.index('\nif [ -d /sys/class/net/eth0 ]; then', start)
    results = {}
    for mode in ('present', 'absent', 'wrong-name', 'missing-epoch', 'malformed', 'signed', 'oversize'):
        with tempfile.TemporaryDirectory(prefix='k2-arm-RTC-') as temporary:
            root = Path(temporary)
            bb = root / 'busybox'
            bb.write_bytes(binary)
            bb.chmod(0o700)
            devices = root / 'rtc'
            devices.mkdir()
            value = {'malformed': 'not-a-clock', 'signed': '-1', 'oversize': '9' * 1000}.get(mode, '1700000000')
            if mode != 'absent':
                rtc = devices / 'rtc0'
                rtc.mkdir()
                (rtc / 'name').write_text('unrelated-rtc\n' if mode == 'wrong-name' else 'sun6i-rtc 7090000.rtc\n')
                if mode != 'missing-epoch':
                    (rtc / 'since_epoch').write_text(value + '\n')
                for name in ('wakealarm', 'nvram', 'flag', 'date', 'time'):
                    (rtc / name).write_text('fixture-protected-RTC-state\n')
            other = devices / 'rtc1'
            other.mkdir()
            (other / 'name').write_text('unrelated-rtc\n')
            (other / 'since_epoch').write_text('fixture-protected-RTC-state\n')
            before = {p: p.read_bytes() for p in devices.rglob('*') if p.is_file()}
            log = root / 'startup.log'
            sleeps = root / 'sleep-arguments'
            invocation = shlex.quote(args.qemu) + ' ' + shlex.quote(str(bb))
            functions = ('cat() { ' + invocation + ' cat "$@"; }\n' +
                         'head() { ' + invocation + ' head "$@"; }\n' +
                         'sleep() { printf "%s\\n" "$*" >>' + shlex.quote(str(sleeps)) + '; }\n')
            script = source[start:end].replace('/sys/class/rtc', shlex.quote(str(devices)))
            script = script.replace('/startup.log', shlex.quote(str(log)))
            script = ('set -eu\n' + functions + 'trap ' +
                      shlex.quote('echo fixture-parent-exit >>' + shlex.quote(str(log))) +
                      ' EXIT\n' + script + '\nwait\n')
            run = subprocess.run([args.qemu, str(bb), 'ash', '-c', script], capture_output=True, timeout=8)
            expected = [('rtc-since-epoch ' + str(sample) + ' rtc0 ' + value[:32]
                         if mode in ('present', 'oversize') else 'rtc-time-unavailable ' + str(sample))
                        for sample in range(1, 5)] + ['fixture-parent-exit']
            assert run.returncode == 0 and not run.stdout and not run.stderr, mode
            assert log.read_text() == '\n'.join(expected) + '\n', mode
            assert sleeps.read_text() == '5\n' * 3, mode
            assert all(p.read_bytes() == data for p, data in before.items()), mode
            results[mode] = True
    args.output.write_text(json.dumps({'cases': results, 'scope':
        'Actual ARM BusyBox with synthetic sysfs and skipped delays; no RTC hardware, setters or GP access'},
        indent=2) + '\n')
    print(json.dumps(results))


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--userspace', type=Path, required=True)
    parser.add_argument('--qemu', default='qemu-arm')
    parser.add_argument('--output', type=Path, required=True)
    smoke(parser.parse_args())
