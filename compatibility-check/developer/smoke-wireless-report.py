#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise the actual ARM BusyBox wireless reporter with synthetic files only."""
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


def validate_report_case(run, name, wanted, query_mode, private, arguments, log, before, results):
    query_ran = name.startswith('query-')
    expected_log = wanted.copy()
    if query_ran:
        captured = (private / 'wireless-capabilities.txt').read_text()
        expected_log += ['--- wireless capabilities ---']
        # A capped stream can end mid-line; construct the exact bytes below.
        status = 'command-complete' if query_mode == 'ok' else 'unavailable'
        suffix = '--- wireless capabilities end ---\nwireless-capabilities-' + status + '\nfixture-parent-exit\n'
        expected_text = '\n'.join(expected_log) + '\n' + captured + suffix
        if query_mode == 'oversize' and len(captured.encode()) != 32768:
            raise ValueError('ARM query output was not capped')
        if arguments.read_text() != 'phy\n':
            raise ValueError('Unexpected query arguments')
    else:
        expected_text = '\n'.join(expected_log + ['fixture-parent-exit']) + '\n'
        if arguments.exists():
            raise ValueError('Query ran without its identity/down prerequisites')
    passed = (run.returncode == 0 and not run.stdout and not run.stderr and
              log.read_text() == expected_text and
              all(p.read_bytes() == value for p, value in before.items()))
    if not passed:
        raise ValueError('ARM wireless reporter failed: ' + name)
    results[name] = True


def prepare_query(query_mode, query, arguments):
    if query_mode is not None:
        body = '#!/bin/sh\nprintf "%s\\n" "$@" >' + shlex.quote(str(arguments)) + '\n'
        body += '[ "$#" = 1 ] && [ "$1" = phy ] || exit 64\n'
        if query_mode == 'ok':
            body += "printf '* 2412 MHz [1]\\n* 5180 MHz [36]\\n'\n"
        elif query_mode == 'error':
            body += "echo fixture-query-error; exit 1\n"
        elif query_mode == 'timeout':
            body += 'exec sleep 30\n'
        else:
            body += 'while :; do echo fixture-query-output; done\n'
        query.write_text(body)
        query.chmod(0o700)


def run_case(args, binary, block, name, expectation, interface, match, flags, wanted, query_mode, results):
    with tempfile.TemporaryDirectory(prefix='k2-arm-reporter-') as temporary:
        root = Path(temporary)
        busybox = root / 'busybox'
        busybox.write_bytes(binary)
        busybox.chmod(0o700)
        expected = root / 'wireless.expected-mac'
        net = root / 'wlan0'
        log = root / 'startup.log'
        log.touch(mode=0o600)
        private = root / 'private'
        private.mkdir(mode=0o700)
        query = root / 'fixture-iw'
        arguments = root / 'query-arguments'
        prepare_query(query_mode, query, arguments)
        if expectation:
            expected.write_text('02:00:00:00:00:01\n')
        if interface:
            net.mkdir()
            (net / 'address').write_text('02:00:00:00:00:01\n' if match else '02:00:00:00:00:02\n')
            (net / 'flags').write_text(flags + '\n')
        before = {p: p.read_bytes() for p in root.rglob('*') if p.is_file() and p != log}
        script = block.replace('/wireless.expected-mac', shlex.quote(str(expected)))
        script = script.replace('/sys/class/net/wlan0', shlex.quote(str(net)))
        script = script.replace('/startup.log', shlex.quote(str(log)))
        script = script.replace('/run/private', shlex.quote(str(private)))
        script = script.replace('/bin/iw', shlex.quote(str(query)))
        script = script.replace('/wireless-regulatory', shlex.quote(str(root / 'no-regulatory-helper')))
        # Skip time in this file-only fixture. An inherited child EXIT trap
        # would add a second marker, exposing accidental PID-1 trap handling.
        invocation = shlex.quote(args.qemu) + ' ' + shlex.quote(str(busybox))
        script = ('set -eu\nsleep() { :; }\ncat() { ' + invocation + ' cat "$@"; }\n' +
                  'head() { ' + invocation + ' head "$@"; }\n' +
                  'timeout() { [ "$1" = -k ] && [ "$2" = 2 ] && [ "$3" = 8 ]; shift 3; ' +
                  invocation + ' timeout -k 1 1 "$@"; }\ntrap ' +
                  shlex.quote('echo fixture-parent-exit >>' + shlex.quote(str(log))) +
                  ' EXIT\n' + script + '\nwait\n')
        run = subprocess.run([args.qemu, str(busybox), 'ash', '-c', script],
                             capture_output=True, timeout=10)
        validate_report_case(run, name, wanted, query_mode, private, arguments, log, before, results)


def smoke(args):
    manifest = json.loads((args.userspace / 'manifest.json').read_text())
    binary = (args.userspace / 'busybox').read_bytes()
    init = (ROOT / 'compatibility-check/runtime/diagnostic/init').read_bytes()
    if (hashlib.sha256(binary).hexdigest() != manifest['files']['busybox'] or
            hashlib.sha256(init).hexdigest() != manifest['init_sha256']):
        raise ValueError('Rebuild userspace before testing its ARM reporter')
    spec = importlib.util.spec_from_file_location('prepare', ROOT / 'compatibility-check/support/prepare-diagnostic.py')
    prepare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prepare)
    prepare.check_static_arm(binary)
    source = init.decode()
    start = source.index('if [ -r /wireless.expected-mac ]; then\n')
    end = source.index('\n# Sample only the declared SoC zone.', start)
    block = source[start:end]
    cases = [('match-down', True, True, True, '0x1002',
              ['wireless-stock-identity-match', 'wireless-interface-down']),
             ('mismatch-down', True, True, False, '0x1002',
              ['wireless-stock-identity-mismatch', 'wireless-interface-down']),
             ('unexpected-up', True, True, True, '0x1003',
              ['wireless-stock-identity-match', 'wireless-interface-unexpectedly-up']),
             ('unknown-flags', True, True, True, 'unknown',
              ['wireless-stock-identity-match', 'wireless-interface-state-unavailable']),
             ('interface-absent', True, False, True, '', ['wireless-interface-unavailable']),
             ('ordinary-image', False, False, True, '', [])]
    cases = [row + (('ok' if row[0] in ('mismatch-down', 'unexpected-up') else None),) for row in cases]
    base_report = ['wireless-stock-identity-match', 'wireless-interface-down']
    for mode in ('ok', 'error', 'timeout', 'oversize'):
        cases.append(('query-' + mode, True, True, True, '0x1002', base_report, mode))
    results = {}
    for name, expectation, interface, match, flags, wanted, query_mode in cases:
        run_case(args, binary, block, name, expectation, interface, match, flags, wanted, query_mode, results)
    result = {'cases': results,
              'scope': 'Actual ARM BusyBox and current reporter block with synthetic files and a mock query process; '
                       'no mounts, network operations, SDIO hardware or firmware execution'}
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--userspace', type=Path, required=True)
    parser.add_argument('--qemu', default='qemu-arm')
    parser.add_argument('--output', type=Path, required=True)
    try:
        smoke(parser.parse_args())
    except (ValueError, OSError, KeyError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f'ARM reporter check failed: {error}\n')
