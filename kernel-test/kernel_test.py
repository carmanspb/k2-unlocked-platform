#!/usr/bin/env python3
"""Stable stock-firmware entry point for a release-qualified kernel-test workflow."""
import argparse
import datetime
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import urllib.parse

PACKAGE = Path(__file__).resolve().parent


def package_manifest():
    manifest = json.loads((PACKAGE / 'release.json').read_text())
    if manifest.get('schema') != 1 or manifest.get('tool') != 'kernel-test':
        raise ValueError('Unsupported kernel-test package')
    if not isinstance(manifest.get('release'), str) or not manifest['release']:
        raise ValueError('Missing package release identifier')
    files = manifest.get('files')
    if not isinstance(files, dict) or not {'kernel-test', 'kernel_test.py', 'WARNING.txt'} <= files.keys():
        raise ValueError('Missing package file manifest or required runtime files')
    for name, expected in files.items():
        if not isinstance(name, str) or not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected):
            raise ValueError('Invalid package checksum')
        parts = name.split('/')
        if not name or any(part in ('', '.', '..') for part in parts) or '\\' in name:
            raise ValueError('Unsafe package path')
        path = PACKAGE.joinpath(*parts)
        parents = [parent for parent in path.parents if parent != PACKAGE and PACKAGE in parent.parents]
        if path.is_symlink() or any(parent.is_symlink() for parent in parents) or not path.is_file():
            raise ValueError('Package file is missing or unsafe: ' + name)
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(128 * 1024), b''):
                digest.update(block)
        if digest.hexdigest() != expected:
            raise ValueError('Package file was modified: ' + name)
    return manifest


def workflow(manifest):
    if manifest.get('workflow_qualified') is not True:
        raise ValueError('This release has no qualified trial/report workflow. No printer changes were made.')
    required = {'workflow.py', 'baseline.py', 'qualification.json', 'slot_log.py', 'boot.img'}
    if not required <= manifest.get('files', {}).keys():
        raise ValueError('Qualified workflow is missing from the verified package')
    url = manifest.get('recovery_url', '')
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != 'https' or not parsed.netloc:
        raise ValueError('The release must provide its reviewed recovery-guide URL')
    spec = importlib.util.spec_from_file_location('kernel_test_workflow', PACKAGE / 'workflow.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not all(callable(getattr(module, name, None)) for name in ('preflight', 'start', 'report')):
        raise ValueError('Unsupported workflow interface')
    return module


def start(manifest, engine):
    state = PACKAGE / 'state'
    if state.exists() or state.is_symlink():
        raise ValueError('A run already exists. Use --report before starting another check.')
    state.mkdir(mode=0o700)
    baseline = engine.preflight(PACKAGE, state)
    if baseline.get('safe_to_trial') is not True:
        print('BLOCKED: preflight did not establish eligibility for a trial.')
        return engine.report(PACKAGE, state)
    for name in ('model', 'serial_number', 'mac_address', 'kernel_build'):
        value = baseline.get(name)
        if not isinstance(value, str) or not value or len(value) > 128 or not value.isprintable():
            raise ValueError('Missing or invalid machine/build identification: ' + name)
    if not re.fullmatch(r'(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}', baseline['mac_address']):
        raise ValueError('Invalid MAC address in preflight')
    wait_seconds = manifest.get('recovery_wait_seconds', 180)
    if type(wait_seconds) is not int or wait_seconds not in (180, 390):
        raise ValueError('Unsupported recovery wait; expected 180 or 390 seconds')
    reconnect_wait = '3 minutes' if wait_seconds == 180 else '6 minutes 30 seconds'
    template = (PACKAGE / 'WARNING.txt').read_text()
    text = template.format(recovery_url=manifest['recovery_url'], reconnect_wait=reconnect_wait, **{
        key: baseline[key] for key in ('model', 'serial_number', 'mac_address', 'kernel_build')})
    print(('\033[1;31m' if sys.stdout.isatty() else '') + text +
          ('\033[0m' if sys.stdout.isatty() else ''))
    if input('Acknowledgment: ').strip() != 'I ACCEPT THE RISKS':
        raise ValueError('Risk acknowledgment was not accepted; no trial was authorized. Use --report for cleanup.')
    receipt = {key: baseline[key] for key in ('model', 'serial_number', 'mac_address', 'kernel_build')}
    receipt.update(accepted=True, accepted_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                   warning_sha256=hashlib.sha256(template.encode()).hexdigest(),
                   warning_version=manifest.get('warning_version', 1), release=manifest['release'],
                   acknowledgment='I ACCEPT THE RISKS', recovery_wait_seconds=wait_seconds,
                   candidate_sha256=manifest.get('files', {}).get('boot.img'))
    descriptor = os.open(state / 'consent.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w') as stream:
        json.dump(receipt, stream, indent=2)
        stream.write('\n')
    return engine.start(PACKAGE, state, receipt)


def stock_baseline(verify=False):
    spec = importlib.util.spec_from_file_location('kernel_test_baseline', PACKAGE / 'baseline.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    directory = PACKAGE / 'baseline'
    if directory.is_symlink():
        raise ValueError('Unsafe baseline directory')
    if verify:
        before = json.loads((directory / 'stock.json').read_text())
        current = module.capture()
        result = module.compare(before, current)
        module.save(directory / 'verification.json', result)
        print('Stock baseline: ' + result['status'])
        print(result['scope'])
        if result['changed_fields'] or result['unavailable_fields']:
            print('See baseline/verification.json for changed or unavailable fields.')
        return 0 if result['status'] == 'passed' else 1
    directory.mkdir(mode=0o700)
    current = module.capture()
    module.save(directory / 'stock.json', current)
    print('Stock baseline saved privately; contains machine serial and MAC addresses.')
    print('No boot settings, partitions, services or hardware controls were changed.')
    print('Unavailable fields: ' + str(len(current['errors'])))
    return 0 if not current['errors'] else 1


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--baseline', action='store_true', help='Capture read-only stock inventory; no trial')
    action.add_argument('--verify-baseline', action='store_true', help='Compare a second stock inventory; no trial')
    action.add_argument('--info', action='store_true', help='Show release and workflow availability')
    action.add_argument('--start', action='store_true', help='Capture stock baseline, preflight and request a trial')
    action.add_argument('--report', action='store_true', help='Complete recovery, report and cleanup after reconnecting')
    parser.add_argument('--manual-recovery', action='store_true', help='Report that a manual power cycle was required')
    args = parser.parse_args()
    if args.manual_recovery and not args.report:
        parser.error('--manual-recovery requires --report')
    try:
        manifest = package_manifest()
        if args.info:
            print('Kernel compatibility check: ' + manifest['release'])
            print('Python: ' + '.'.join(str(value) for value in sys.version_info[:3]))
            print('Workflow: ' + ('qualified release backend' if manifest.get('workflow_qualified') else 'setup only'))
            return 0
        if args.baseline or args.verify_baseline:
            if 'baseline.py' not in manifest['files']:
                raise ValueError('Stock baseline module is missing from the verified package')
            return stock_baseline(args.verify_baseline)
        engine = workflow(manifest)
        descriptor = os.open(PACKAGE / 'kernel-test.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, 'w') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('Another kernel-test operation is running')
            if args.start:
                return start(manifest, engine)
            if args.manual_recovery:
                return engine.report(PACKAGE, PACKAGE / 'state', manual_recovery=True)
            return engine.report(PACKAGE, PACKAGE / 'state')
    except (OSError, ValueError, EOFError) as error:
        parser.exit(1, 'Kernel test stopped: ' + str(error) + '\n')


if __name__ == '__main__':
    sys.exit(main())
