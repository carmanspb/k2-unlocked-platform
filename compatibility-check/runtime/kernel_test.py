#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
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
import stat
import sys
import subprocess
import struct
import urllib.parse

from progress_display import REPORT_STAGES, START_STAGES, announce, notice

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


def shared_preflight(manifest, stock):
    """Check factory identity against the ARM selector's inputs before staging."""
    require_stock_firmware(stock)
    kernel = manifest.get('kernel')
    if not isinstance(kernel, dict):
        raise ValueError('This package has no shared kernel')
    release = kernel.get('release')
    if (not isinstance(release, str) or
            not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-k2unlocked-[0-9]+\.[0-9]+\.[0-9]+', release) or
            kernel.get('filename') != release + '.img' or
            kernel.get('models') not in (['k2-plus', 'k2-pro'], ['k2-plus', 'k2-pro', 'k2']) or
            manifest['files'].get(release + '.img') != kernel.get('sha256') or
            release + '.img' not in manifest['files']):
        raise ValueError('Invalid shared kernel identity')

    factory = stock.command(['/usr/bin/keybox', '-r', 'model'])
    records = re.findall(r'(?m)^(?:\[sst\] )?model = ([A-Za-z0-9_-]{1,64})$', factory)
    model = {'F008': 'k2-plus', 'F012': 'k2-pro', 'F021': 'k2'}.get(records[0]) if len(records) == 1 else None
    if model not in kernel['models']:
        raise ValueError('Factory model is missing, ambiguous, or unsupported')
    if model == 'k2':
        load_baseline().base_trial_profile(stock, check_version=False)
        return model

    compatible = stock.read('/proc/device-tree/compatible', binary=True).split(b'\0')
    plus = b'creality,k2plus' in compatible
    pro = b'creality,k2pro' in compatible
    selector = load_baseline().panel_model(stock.read('/proc/cmdline').split())
    if (b'creality,k2' in compatible or (plus and model != 'k2-plus') or
            (pro and model != 'k2-pro') or selector != model):
        raise ValueError('Factory model disagrees with the stock device tree or kernel boot selector')
    return model


def require_stock_firmware(stock=None):
    if Path('/etc/k2-unlocked').is_dir():
        raise ValueError('Reboot into stock Creality firmware before running the compatibility check')
    command = stock.read('/proc/cmdline') if stock is not None else Path('/proc/cmdline').read_text()
    if isinstance(command, bytes):
        command = command.decode('utf-8', errors='replace')
    if any(arg.startswith('k2_dev_origin=') for arg in command.split()):
        raise ValueError('Reboot into stock Creality firmware before running the compatibility check')


def shared_payloads(package, manifest, normal_slot):
    """Return the verified stageable pair for the inactive slot."""
    if normal_slot not in ('A', 'B'):
        raise ValueError('Unknown normal slot')
    if manifest.get('trial_rootfs') != 'rootfs.squashfs':
        raise ValueError('Missing shared trial rootfs')
    boot_name = manifest['kernel']['filename']
    rootfs_name = manifest['trial_rootfs']
    expected = manifest['files']
    if boot_name != manifest['kernel']['release'] + '.img' or not re.fullmatch(
            r'[0-9]+\.[0-9]+\.[0-9]+-k2unlocked-[0-9]+\.[0-9]+\.[0-9]+\.img', boot_name):
        raise ValueError('Invalid shared boot image filename')

    result = []
    for name, limit in ((boot_name, 16 * 1024 * 1024), (rootfs_name, 32 * 1024 * 1024)):
        descriptor = os.open(package / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(descriptor, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or not 96 <= info.st_size <= limit:
                raise ValueError(f'Invalid shared trial payload size: {name}')
            header = stream.read(2048 if name == boot_name else 96)
            if name == boot_name:
                if (info.st_size != limit or not header.startswith(b'ANDROID!') or
                        struct.unpack_from('<II', header, 36) != (2048, 2)):
                    raise ValueError('Invalid shared Android v2 boot image')
            elif (not header.startswith(b'hsqs') or
                  struct.unpack_from('<HH', header, 28) != (4, 0) or
                  not 96 <= struct.unpack_from('<Q', header, 40)[0] <= info.st_size):
                raise ValueError('Invalid shared SquashFS trial rootfs')
            stream.seek(0)
            digest = hashlib.sha256()
            for block in iter(lambda: stream.read(128 * 1024), b''):
                digest.update(block)
            if digest.hexdigest() != expected.get(name):
                raise ValueError(f'Shared trial payload checksum differs: {name}')
            result.append(dict(path=package / name, size=info.st_size, sha256=digest.hexdigest()))
    target = 'B' if normal_slot == 'A' else 'A'
    return {'boot' + target: result[0], 'rootfs' + target: result[1]}


def workflow(manifest):
    required = {'shared_workflow.py', 'shared_transaction.py', 'pair_transaction.py', 'pair_storage.py',
                'stock_helpers.py', 'baseline.py', 'device_tree.py', 'boot-selection.py', 'fw_env.config', 'root_slot_evidence.py',
                'stock-boot-template', 'WARNING.txt', 'rootfs.squashfs', 'report_recommendation.py'}
    if (manifest.get('trial_kind') != 'shared-kernel-rootfs' or
            manifest.get('workflow_qualified') is not True or not required <= manifest.get('files', {}).keys()):
        raise ValueError('This release has no qualified shared trial/report workflow. No printer changes were made.')
    url = urllib.parse.urlparse(manifest.get('recovery_url', ''))
    if url.scheme != 'https' or not url.netloc:
        raise ValueError('Shared trials require their reviewed recovery-guide URL')
    spec = importlib.util.spec_from_file_location('kernel_test_shared_workflow', PACKAGE / 'shared_workflow.py')
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    return engine


def show_warning(manifest, baseline):
    for name in ('model', 'serial_number', 'mac_address', 'kernel_build'):
        value = baseline.get(name)
        if not isinstance(value, str) or not value or len(value) > 128 or not value.isprintable():
            raise ValueError('Missing or invalid machine/build identification: ' + name)
    if not re.fullmatch(r'(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}', baseline['mac_address']):
        raise ValueError('Invalid MAC address in preflight')
    wait_seconds = manifest.get('recovery_wait_seconds', 600)
    if type(wait_seconds) is not int or wait_seconds != 600:
        raise ValueError('Unsupported recovery wait; expected 600 seconds')
    reconnect_wait = '10 minutes'
    template = (PACKAGE / 'WARNING.txt').read_text()
    recovery_url = manifest['recovery_url']
    flashing_url = urllib.parse.urlsplit(recovery_url)._replace(
        fragment='if-the-original-firmware-still-will-not-start').geturl()
    text = template.format(recovery_url=recovery_url, flashing_url=flashing_url,
                           reconnect_wait=reconnect_wait, **{
        key: baseline[key] for key in ('model', 'serial_number', 'mac_address', 'kernel_build')})
    print('Checks passed. Read the warning below before continuing.\n', flush=True)
    if sys.stdout.isatty() and 'NO_COLOR' not in os.environ:
        warning, separator, explanation = text.partition('\n\n')
        text = '\033[1;31m' + warning + '\033[0m' + separator + explanation
    print(text)
    return template, wait_seconds


def make_receipt(manifest, baseline, template, wait_seconds, acknowledgment, engine):
    notice('Acknowledgment accepted. Rechecking the test files and boot settings before backup…')
    receipt = {key: baseline[key] for key in ('model', 'serial_number', 'mac_address', 'kernel_build')}
    receipt.update(accepted=True, accepted_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                   warning_sha256=hashlib.sha256(template.encode()).hexdigest(),
                   warning_version=manifest.get('warning_version', 1), release=manifest['release'],
                   acknowledgment=acknowledgment, recovery_wait_seconds=wait_seconds,
                   candidate_sha256=manifest.get('files', {}).get(manifest.get('kernel', {}).get('filename', 'boot.img')),
                   rootfs_candidate_sha256=manifest.get('files', {}).get('rootfs.squashfs'),
                   purpose=getattr(engine, 'PURPOSE', 'kernel-compatibility-trial'))
    return receipt


def save_consent(state, receipt):
    descriptor = os.open(state / 'consent.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w') as stream:
        json.dump(receipt, stream, indent=2)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())
    descriptor = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def start(manifest, engine, *, reuse_staged=False, snapshot=None):
    engine.check_logging_parent(PACKAGE)
    state = PACKAGE / 'state'
    engine.discard_unstarted(state)
    if not reuse_staged:
        if state.exists() or state.is_symlink():
            raise ValueError('A run already exists. Use --report before starting another check.')
        state.mkdir(mode=0o700)
    notice('Checking the current boot slot and storage layout…')
    baseline = (engine.reuse_preflight(PACKAGE, state) if reuse_staged else engine.preflight(PACKAGE, state))
    if baseline.get('safe_to_trial') is not True:
        print('BLOCKED: preflight did not establish eligibility for a trial.')
        return engine.report(PACKAGE, state)
    if baseline.get('normal_slot') in ('A', 'B') and manifest.get('kernel'):
        normal = baseline['normal_slot']
        target = 'B' if normal == 'A' else 'A'
        print(f'Current/default slot: {normal}. Test slot: {target}.')
        for name in (manifest['kernel']['filename'], manifest['trial_rootfs']):
            size = (PACKAGE / name).stat().st_size / (1024 * 1024)
            print(f'Test image: {name} ({size:,.1f} MiB)')
    template, wait_seconds = show_warning(manifest, baseline)
    acknowledgment = 'I ACCEPT THE RISKS, INCLUDING POTENTIAL DAMAGE'
    try:
        accepted = input('Acknowledgment: ') == acknowledgment
    except (KeyboardInterrupt, EOFError):
        if not reuse_staged:
            engine.discard_unstarted(state)
        print('\nCanceled before staging. No boot settings changed.', flush=True)
        return 130
    if not accepted:
        if not reuse_staged:
            engine.discard_unstarted(state)
        print('Canceled before staging. No boot settings changed.', flush=True)
        return 0
    receipt = make_receipt(manifest, baseline, template, wait_seconds, acknowledgment, engine)
    if reuse_staged:
        engine.prepare_reuse(PACKAGE, state)
    save_consent(state, receipt)
    if snapshot is not None:
        engine.save_assessment(state, snapshot)
    if reuse_staged:
        return engine.start(PACKAGE, state, receipt, reuse_staged=True)
    return engine.start(PACKAGE, state, receipt)


def load_baseline():
    spec = importlib.util.spec_from_file_location('kernel_test_baseline', PACKAGE / 'baseline.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def checked_target(module, stock, *, allow_base):
    factory = stock.command(['/usr/bin/keybox', '-r', 'model'])
    records = re.findall(r'(?m)^(?:\[sst\] )?model = (.*)$', factory)
    models = {'F008': 'k2-plus', 'F012': 'k2-pro', 'F021': 'k2'}
    if len(records) != 1 or records[0] not in models:
        raise ValueError('Factory model is missing, ambiguous, or unsupported')
    model = models[records[0]]
    if model == 'k2' and allow_base:
        return model
    if model == 'k2':
        raise ValueError('Run python3 kernel-test.py --hardware-report for a base K2 hardware report.')
    module.require_stock_version(model, stock.command(['fw_printenv', '-n', 'version']))
    return model


def stock_baseline(verify=False):
    require_stock_firmware()
    module = load_baseline()
    checked_target(module, module.Stock(), allow_base=False)
    directory = PACKAGE / 'baseline'
    if directory.is_symlink():
        raise ValueError('Unsafe baseline directory')
    if verify:
        before = json.loads((directory / 'stock.json').read_text())
        current = module.capture(include_regulatory=True)
        result = module.compare(before, current)
        module.save(directory / 'verification.json', result)
        print('Stock baseline: ' + result['status'])
        print(result['scope'])
        if result['changed_fields'] or result['unavailable_fields']:
            print('See baseline/verification.json for changed or unavailable fields.')
        return 0 if result['status'] == 'passed' else 1
    directory.mkdir(mode=0o700)
    current = module.capture(include_regulatory=True)
    module.save(directory / 'stock.json', current)
    print('Stock baseline saved privately; contains machine serial and MAC addresses.')
    print('No boot settings, partitions, services or hardware controls were changed.')
    print('Unavailable fields: ' + str(len(current['errors'])))
    return 0 if not current['errors'] else 1


def show_info(manifest):
    print('K2 kernel compatibility check')
    print('Bundle: ' + manifest['release'])
    kernel = manifest.get('kernel', {}).get('release')
    if isinstance(kernel, str):
        print('Kernel: ' + kernel)
    if manifest.get('workflow_qualified') is not True or manifest.get('trial_kind') != 'shared-kernel-rootfs':
        print('This bundle is for setup only. It cannot start a kernel trial.')
        return

    if 'k2' in manifest.get('trial_models', []):
        print('Base K2 supports a one-time kernel check only. Installation remains unavailable.')
    print('Checks whether the kernel starts, selects the correct device tree, and mounts the test filesystem.')
    print('Start from stock Creality. The check backs up the inactive slot and uses it for one boot.')
    print('Your current slot stays the default. After stock returns, run --report to restore the inactive slot.')
    warning = 'Warning:'
    if sys.stdout.isatty() and 'NO_COLOR' not in os.environ:
        warning = '\033[31m' + warning + '\033[0m'
    print(warning + ' The check writes to printer storage. Boot failure, data loss, or hardware damage is possible.')
    print('To start the check, run: python3 kernel-test.py --start')


def check_bundle_preflight(manifest):
    try:
        baseline = load_baseline()
        stock = baseline.Stock()
        model = shared_preflight(manifest, stock)
        if model == 'k2':
            baseline.base_trial_profile(stock)
        else:
            baseline.require_stock_version(model, stock.command(['fw_printenv', '-n', 'version']))
        if 'trial_rootfs' in manifest:
            from pair_storage import validate_partition_map

            notice('Checking that both A and B firmware slots are available…')
            partitions, errors = baseline.partition_inventory(stock)
            if errors:
                raise ValueError('Could not read stock partition metadata: ' + ', '.join(errors))
            validate_partition_map(partitions)
            if manifest.get('workflow_qualified') is True and model not in manifest.get('trial_models', []):
                raise ValueError('This bundle does not offer a trial for this model')
            roots = [item[5:] for item in stock.read('/proc/cmdline').split()
                     if item.startswith('root=')]
            slots = {'/dev/mmcblk0p6': 'A', '/dev/mmcblk0p7': 'B'}
            if len(roots) != 1 or roots[0] not in slots:
                raise ValueError('Stock boot arguments do not identify one supported root slot')
            shared_payloads(PACKAGE, manifest, slots[roots[0]])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ValueError(f'Shared kernel preflight failed: {error}') from error


def run_locked(manifest, args, snapshot=None):
    require_stock_firmware()
    engine = workflow(manifest)
    descriptor = os.open(PACKAGE / 'kernel-test.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('Another kernel-test operation is running')
        if args.reuse_staged:
            return start(manifest, engine, reuse_staged=True, snapshot=snapshot)
        if args.start:
            return start(manifest, engine, snapshot=snapshot)
        if args.keep_staged:
            return engine.report(PACKAGE, PACKAGE / 'state', manual_recovery=args.manual_recovery,
                                 keep_staged=True)
        if args.manual_recovery:
            return engine.report(PACKAGE, PACKAGE / 'state', manual_recovery=True)
        return engine.report(PACKAGE, PACKAGE / 'state')


def execute(args, parser):
    snapshot = None
    try:
        if args.start:
            announce(START_STAGES, 'verify')
        elif args.report:
            announce(REPORT_STAGES, 'verify')
        manifest = package_manifest()
        if args.reuse_staged and manifest.get('trial_kind') != 'shared-kernel-rootfs':
            parser.error('--reuse-staged requires the shared kernel compatibility workflow')
        if args.keep_staged and manifest.get('trial_kind') != 'shared-kernel-rootfs':
            parser.error('--keep-staged requires the shared kernel compatibility workflow')
        if args.info:
            show_info(manifest)
            return 0
        if args.baseline or args.verify_baseline:
            if 'baseline.py' not in manifest['files']:
                raise ValueError('Stock baseline module is missing from the verified package')
            return stock_baseline(args.verify_baseline)
        if args.preflight or (args.start and 'kernel' in manifest):
            if 'baseline.py' not in manifest['files']:
                raise ValueError('Stock baseline module is missing from the verified package')
            inventory = load_baseline()
            stock = inventory.Stock()
            if 'qualification.json' in manifest['files']:
                stock.moonraker_port = workflow(manifest).report_port(PACKAGE)
            snapshot = inventory.support_snapshot(stock)
            if checked_target(inventory, stock, allow_base=True) == 'k2':
                require_stock_firmware()
                if 'k2' not in manifest.get('trial_models', []):
                    print(inventory.support_report(snapshot, 'Hardware report only (base K2)'))
                    print('This bundle has no base K2 trial. No slot was staged.')
                    return 0
            check_bundle_preflight(manifest)
            if args.start:
                warning = inventory.cfs_warning(snapshot)
                if warning:
                    print(warning, flush=True)
            if args.preflight:
                print(inventory.support_report(snapshot, 'Preflight passed (hardware trial not run)'))
                print('Preflight passed.')
                return 0
        return run_locked(manifest, args, snapshot)
    except KeyboardInterrupt:
        parser.exit(130, '\nKernel test interrupted. If staging began, run --report from stock Creality.\n')
    except (OSError, ValueError, KeyError, EOFError, subprocess.SubprocessError) as error:
        if snapshot is not None:
            print(inventory.support_report(snapshot, 'Compatibility check stopped', error), flush=True)
        parser.exit(1, 'Kernel test stopped: ' + str(error) + '\n')


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--baseline', action='store_true', help='Collect stock hardware information without starting a trial')
    action.add_argument('--verify-baseline', action='store_true', help='Compare stock hardware information without starting a trial')
    action.add_argument('--info', action='store_true', help='Show what this bundle checks and what it changes')
    action.add_argument('--preflight', action='store_true', help='Check shared kernel model and boot selector without staging')
    action.add_argument('--start', action='store_true', help='Capture stock baseline, preflight and request a trial')
    action.add_argument('--report', action='store_true', help='Complete recovery, report and cleanup after reconnecting')
    parser.add_argument('--manual-recovery', action='store_true', help='Report that a manual power cycle was required')
    parser.add_argument('--reuse-staged', action='store_true', help='Developer start: reuse the original verified backup')
    parser.add_argument('--keep-staged', action='store_true', help='Developer report: leave the test slot staged')
    args = parser.parse_args()
    if args.manual_recovery and not args.report:
        parser.error('--manual-recovery requires --report')
    if args.reuse_staged and not args.start:
        parser.error('--reuse-staged requires --start')
    if args.keep_staged and not args.report:
        parser.error('--keep-staged requires --report')
    return execute(args, parser)


if __name__ == '__main__':
    sys.exit(main())
