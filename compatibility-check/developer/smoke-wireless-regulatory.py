#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check fixed regulatory getters under ARM BusyBox using a mock iw only."""
import argparse
import hashlib
import importlib.util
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
    source = (ROOT / 'compatibility-check/runtime/diagnostic/wireless-regulatory').read_text()
    if (hashlib.sha256(binary).hexdigest() != manifest['files']['busybox'] or
            hashlib.sha256(source.encode()).hexdigest() != manifest['wireless_regulatory_sha256']):
        raise ValueError('Rebuild query-enabled userspace before testing regulatory reporting')
    spec = importlib.util.spec_from_file_location('prepare', ROOT / 'compatibility-check/support/prepare-diagnostic.py')
    prepare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prepare)
    prepare.check_static_arm(binary)
    result = {}
    for mode in ('ok', 'error', 'timeout', 'oversize', 'mismatch', 'up', 'unknown', 'arguments'):
        with tempfile.TemporaryDirectory(prefix='k2-arm-regulatory-') as temporary:
            root = Path(temporary)
            bb = root / 'busybox'
            bb.write_bytes(binary)
            bb.chmod(0o700)
            (root / 'address').write_text('02:00:00:00:00:02' if mode == 'mismatch' else '02:00:00:00:00:01')
            (root / 'expected').write_text('02:00:00:00:00:01')
            (root / 'flags').write_text({'up': '0x1003', 'unknown': 'invalid'}.get(mode, '0x1002'))
            private = root / 'private'
            private.mkdir(mode=0o700)
            calls = root / 'calls'
            mock = root / 'iw'
            # The fixture validates the full getter argv before returning data.
            mock.write_text('''#!/bin/sh
set -eu
printf '%s\\n' "$*" >>''' + shlex.quote(str(calls)) + '''
if [ "$*" = 'reg get' ]; then echo fixture-domain; exit 0; fi
[ "$#" = 7 ] && [ "$1 $2 $3 $4 $5 $6" = 'dev wlan0 vendor recv 0x001018 0x1' ] || exit 64
case "$7" in
  */wireless-country.get) query=country ;;
  */wireless-clmver.get) query=clmver ;;
  *) exit 64 ;;
esac
if [ "$query" = country ]; then
''' + {'error': 'exit 1\n', 'timeout': 'exec sleep 30\n',
       'oversize': 'while :; do echo fixture-oversize; done\n'}.get(mode, ':\n') + '''fi
echo "fixture-$query"
''')
            mock.chmod(0o700)
            script = source.replace('/sys/class/net/wlan0/address', str(root / 'address'))
            script = script.replace('/sys/class/net/wlan0/flags', str(root / 'flags'))
            script = script.replace('/wireless.expected-mac', str(root / 'expected'))
            script = script.replace('/run/private', str(private)).replace('/bin/iw', str(mock))
            script = script.replace('"/wireless-$query.get"', '"' + str(root) + '/wireless-$query.get"')
            invocation = shlex.quote(args.qemu) + ' ' + shlex.quote(str(bb))
            functions = ('cat() { ' + invocation + ' cat "$@"; }\n' +
                         'head() { ' + invocation + ' head "$@"; }\n' +
                         'timeout() { [ "$1 $2 $3" = "-k 2 8" ]; shift 3; ' +
                         invocation + ' timeout -k 1 1 "$@"; }\n')
            script = script.replace('set -eu\n', 'set -eu\n' + functions, 1)
            before = {p: p.read_bytes() for p in root.iterdir() if p.is_file()}
            run = subprocess.run([args.qemu, str(bb), 'ash', '-c', script, 'fixture'] +
                                 (['unexpected'] if mode == 'arguments' else []),
                                 capture_output=True, timeout=8)
            if mode in ('mismatch', 'up', 'unknown', 'arguments'):
                assert run.returncode != 0 and not calls.exists() and not run.stdout
            else:
                assert run.returncode == 0 and not run.stderr
                expected = ['reg get'] + ['dev wlan0 vendor recv 0x001018 0x1 ' +
                            str(root / ('wireless-' + name + '.get')) for name in ('country', 'clmver')]
                assert calls.read_text().splitlines() == expected
                for name in ('domain', 'country', 'clmver'):
                    status = 'unavailable' if name == 'country' and mode in ('error', 'timeout', 'oversize') else 'complete'
                    assert ('wireless-regulatory-' + name + '-' + status).encode() in run.stdout
                    data = (private / ('regulatory-' + name + '.txt')).read_bytes()
                    assert len(data) <= 8192
                    if mode == 'oversize' and name == 'country':
                        assert len(data) == 8192
            assert all(p.read_bytes() == data for p, data in before.items())
            result[mode] = True
    args.output.write_text(json.dumps({'cases': result, 'scope':
        'Actual ARM BusyBox helper with mock iw; no firmware or network operations'}, indent=2) + '\n')
    print(json.dumps(result))


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--userspace', type=Path, required=True)
    parser.add_argument('--qemu', default='qemu-arm')
    parser.add_argument('--output', type=Path, required=True)
    smoke(parser.parse_args())
