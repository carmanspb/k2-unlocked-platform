#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check the ARM SoC-temperature reporter using synthetic sysfs only."""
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
        raise ValueError('Rebuild userspace before testing its temperature reporter')
    start = source.index('# Sample only the declared SoC zone.')
    end = source.index('\n# Read only RTC time;', start)
    results = {}
    for mode in ('present', 'negative', 'absent', 'wrong-type', 'missing-temp', 'malformed',
                 'sign-only', 'double-negative', 'embedded-minus', 'oversize'):
        with tempfile.TemporaryDirectory(prefix='k2-arm-temperature-') as temporary:
            root = Path(temporary)
            bb = root / 'busybox'
            bb.write_bytes(binary)
            bb.chmod(0o700)
            zones = root / 'thermal'
            zones.mkdir()
            log = root / 'startup.log'
            sleeps = root / 'sleep-arguments'
            value = {'negative': '-500', 'malformed': 'not-a-temperature',
                     'sign-only': '-', 'double-negative': '--500', 'embedded-minus': '5-00',
                     'oversize': '9' * 1000}.get(mode, '35711')
            if mode != 'absent':
                zone = zones / 'thermal_zone0'
                zone.mkdir()
                (zone / 'type').write_text('unrelated-zone\n' if mode == 'wrong-type' else 'cpu-thermal\n')
                if mode != 'missing-temp':
                    (zone / 'temp').write_text(value + '\n')
                for name in ('emul_temp', 'policy', 'trip_point_0_temp', 'calibration'):
                    (zone / name).write_text('fixture-private-calibration\n')
            other = zones / 'thermal_zone1'
            other.mkdir()
            (other / 'type').write_text('unrelated-zone\n')
            (other / 'temp').write_text('fixture-private-calibration\n')
            before = {p: p.read_bytes() for p in zones.rglob('*') if p.is_file()}
            invocation = shlex.quote(args.qemu) + ' ' + shlex.quote(str(bb))
            functions = ('cat() { ' + invocation + ' cat "$@"; }\n' +
                         'head() { ' + invocation + ' head "$@"; }\n' +
                         'sleep() { printf "%s\\n" "$*" >>' + shlex.quote(str(sleeps)) + '; }\n')
            script = source[start:end].replace('/sys/class/thermal', shlex.quote(str(zones)))
            script = script.replace('/startup.log', shlex.quote(str(log)))
            script = ('set -eu\n' + functions + 'trap ' +
                      shlex.quote('echo fixture-parent-exit >>' + shlex.quote(str(log))) +
                      ' EXIT\n' + script + '\nwait\n')
            run = subprocess.run([args.qemu, str(bb), 'ash', '-c', script],
                                 capture_output=True, timeout=8)
            expected = []
            for sample in range(1, 5):
                if mode in ('present', 'negative', 'oversize'):
                    expected.append(f'cpu-temperature-mC {sample} thermal_zone0 {value[:32]}')
                else:
                    expected.append(f'cpu-temperature-unavailable {sample}')
            expected.append('fixture-parent-exit')
            assert run.returncode == 0 and not run.stdout and not run.stderr, mode
            assert log.read_text() == '\n'.join(expected) + '\n', mode
            assert sleeps.read_text() == '5\n' * 3, mode
            assert all(p.read_bytes() == data for p, data in before.items()), mode
            results[mode] = True
    args.output.write_text(json.dumps({'cases': results, 'scope':
        'Actual ARM BusyBox reporter with synthetic sysfs and skipped delays; no sensors or cooling controls'},
        indent=2) + '\n')
    print(json.dumps(results))


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--userspace', type=Path, required=True)
    parser.add_argument('--qemu', default='qemu-arm')
    parser.add_argument('--output', type=Path, required=True)
    smoke(parser.parse_args())
