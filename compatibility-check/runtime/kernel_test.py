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
import stat
import sys
import subprocess
import struct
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


def shared_preflight(manifest, stock):
    """Check factory identity against the ARM selector's inputs before staging."""
    kernel = manifest.get('kernel')
    if not isinstance(kernel, dict):
        raise ValueError('This package has no shared kernel')
    release = kernel.get('release')
    if (not isinstance(release, str) or
            not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-k2unlocked-[0-9]+\.[0-9]+\.[0-9]+', release) or
            kernel.get('filename') != release + '.img' or
            kernel.get('models') != ['k2-plus', 'k2-pro'] or
            manifest['files'].get(release + '.img') != kernel.get('sha256') or
            release + '.img' not in manifest['files']):
        raise ValueError('Invalid shared kernel identity')

    factory = stock.command(['/usr/bin/keybox', '-r', 'model'])
    records = re.findall(r'(?m)^model = ([A-Za-z0-9_-]{1,64})$', factory)
    model = {'F008': 'k2-plus', 'F012': 'k2-pro'}.get(records[0]) if len(records) == 1 else None
    if model is None:
        raise ValueError('Factory identity is missing, ambiguous, or outside K2 Plus and K2 Pro')

    compatible = stock.read('/proc/device-tree/compatible', binary=True).split(b'\0')
    plus = b'creality,k2plus' in compatible
    pro = b'creality,k2pro' in compatible
    panel = [arg for arg in stock.read('/proc/cmdline').split() if arg.startswith('lcm_id=')]
    if len(panel) > 1:
        raise ValueError('Stock boot arguments identify multiple panels')
    # The shared image may supply the bootloader control tree. Verify the
    # panel argument independently of the currently running stock tree.
    selector = 'k2-pro' if panel == ['lcm_id=st7701_9bit_mipi_tjc_480_800'] else 'k2-plus'
    if (plus and model != 'k2-plus') or (pro and model != 'k2-pro') or selector != model:
        raise ValueError('Factory model disagrees with the stock device tree or kernel boot selector')
    return model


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
    if manifest.get('trial_kind') == 'shared-kernel-rootfs':
        required = {'shared_workflow.py', 'shared_transaction.py', 'pair_transaction.py', 'pair_storage.py',
                    'workflow.py', 'baseline.py', 'boot-selection.py', 'fw_env.config',
                    'shared-qualification.json', 'WARNING-PAIRED.txt', 'rootfs.squashfs'}
        if manifest.get('workflow_qualified') is not True or not required <= manifest.get('files', {}).keys():
            raise ValueError('This release has no qualified shared trial/report workflow. No printer changes were made.')
        url = urllib.parse.urlparse(manifest.get('recovery_url', ''))
        if url.scheme != 'https' or not url.netloc:
            raise ValueError('Shared trials require their reviewed recovery-guide URL')
        spec = importlib.util.spec_from_file_location('kernel_test_shared_workflow', PACKAGE / 'shared_workflow.py')
        engine = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(engine)
        return engine
    if manifest.get('trial_kind') == 'kernel-rootfs':
        return paired_workflow(manifest)
    if manifest.get('workflow_qualified') is not True:
        raise ValueError('This release has no qualified trial/report workflow. No printer changes were made.')
    if manifest.get('trial_kind', 'kernel-only') != 'kernel-only':
        raise ValueError('This backend does not qualify kernel/rootfs pair trials. No printer changes were made.')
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


def paired_workflow(manifest):
    if manifest.get('paired_workflow_qualified') is not True:
        raise ValueError('This package does not qualify kernel/rootfs pair trials. No printer changes were made.')
    required = {'pair_workflow.py', 'pair_image.py', 'pair_recovery.py', 'pair_control.py',
                'pair_transaction.py', 'pair_storage.py', 'baseline.py', 'workflow.py', 'slot_log.py',
                'qualification.json', 'pair-route.json', 'pair-route-evidence.json', 'pair-recovery.json', 'boot.img',
                'rootfs.squashfs', 'WARNING-PAIRED.txt'}
    if not required <= manifest.get('files', {}).keys():
        raise ValueError('Paired workflow is missing verified recovery or payload files')
    url = urllib.parse.urlparse(manifest.get('recovery_url', ''))
    if url.scheme != 'https' or not url.netloc:
        raise ValueError('Paired workflow requires its reviewed recovery-guide URL')
    spec = importlib.util.spec_from_file_location('kernel_test_pair_workflow', PACKAGE / 'pair_workflow.py')
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    engine.control.check_location(PACKAGE)
    return engine


def stock_control(manifest):
    if manifest.get('stock_control_qualified') is not True or manifest.get('trial_kind') != 'stock-pair-control':
        raise ValueError('This package has no qualified stock-only pair recovery control. No printer changes were made.')
    required = {'pair_control.py', 'pair_transaction.py', 'pair_storage.py', 'workflow.py',
                'baseline.py', 'qualification.json', 'WARNING-STOCK-CONTROL.txt', 'rootfs.squashfs'}
    if not required <= manifest.get('files', {}).keys():
        raise ValueError('Stock-only control is missing verified files')
    url = urllib.parse.urlparse(manifest.get('recovery_url', ''))
    if url.scheme != 'https' or not url.netloc:
        raise ValueError('Stock-only control requires its reviewed recovery-guide URL')
    spec = importlib.util.spec_from_file_location('kernel_test_pair_control', PACKAGE / 'pair_control.py')
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    engine.check_location(PACKAGE)
    return engine


def start(manifest, engine):
    if manifest.get('trial_kind') == 'shared-kernel-rootfs':
        engine.check_logging_parent(PACKAGE)
    state = PACKAGE / 'state'
    if state.exists() or state.is_symlink():
        raise ValueError('A run already exists. Use --report before starting another check.')
    state.mkdir(mode=0o700)
    print('Preflight: checking the running firmware, printer and test bundle.', flush=True)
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
    warning_file = getattr(engine, 'WARNING_FILE', 'WARNING.txt')
    if warning_file not in manifest.get('files', {}) and warning_file != 'WARNING.txt':
        raise ValueError('Control warning is missing from the verified package')
    template = (PACKAGE / warning_file).read_text()
    text = template.format(recovery_url=manifest['recovery_url'], reconnect_wait=reconnect_wait, **{
        key: baseline[key] for key in ('model', 'serial_number', 'mac_address', 'kernel_build')})
    print(('\033[1;31m' if sys.stdout.isatty() else '') + text +
          ('\033[0m' if sys.stdout.isatty() else ''))
    acknowledgment = ('I ACCEPT THE RISKS' if manifest.get('trial_kind') == 'stock-pair-control'
                      else 'I ACCEPT THE RISKS, INCLUDING POTENTIAL DAMAGE')
    if input('Acknowledgment: ').strip() != acknowledgment:
        raise ValueError('Risk acknowledgment was not accepted; no trial was authorized. Use --report for cleanup.')
    receipt = {key: baseline[key] for key in ('model', 'serial_number', 'mac_address', 'kernel_build')}
    receipt.update(accepted=True, accepted_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                   warning_sha256=hashlib.sha256(template.encode()).hexdigest(),
                   warning_version=manifest.get('warning_version', 1), release=manifest['release'],
                   acknowledgment=acknowledgment, recovery_wait_seconds=wait_seconds,
                   candidate_sha256=manifest.get('files', {}).get(manifest.get('kernel', {}).get('filename', 'boot.img')),
                   rootfs_candidate_sha256=manifest.get('files', {}).get('rootfs.squashfs'),
                   purpose=getattr(engine, 'PURPOSE', 'kernel-compatibility-trial'))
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
    return engine.start(PACKAGE, state, receipt)


def load_baseline():
    spec = importlib.util.spec_from_file_location('kernel_test_baseline', PACKAGE / 'baseline.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stock_baseline(verify=False):
    module = load_baseline()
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


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--baseline', action='store_true', help='Capture read-only stock inventory; no trial')
    action.add_argument('--verify-baseline', action='store_true', help='Compare a second stock inventory; no trial')
    action.add_argument('--info', action='store_true', help='Show release and workflow availability')
    action.add_argument('--preflight', action='store_true', help='Check shared kernel model and boot selector without staging')
    action.add_argument('--start', action='store_true', help='Capture stock baseline, preflight and request a trial')
    action.add_argument('--qualify-pair-recovery', action='store_true', help='Stage/restore inactive data on stock; never boot a candidate')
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
            print('Workflow: ' + ('qualified paired development backend' if manifest.get('paired_workflow_qualified') else
                                  'qualified stock-only recovery control' if manifest.get('stock_control_qualified') else
                                  'qualified release backend' if manifest.get('workflow_qualified') else 'setup only'))
            return 0
        if args.baseline or args.verify_baseline:
            if 'baseline.py' not in manifest['files']:
                raise ValueError('Stock baseline module is missing from the verified package')
            return stock_baseline(args.verify_baseline)
        if args.preflight or (args.start and 'kernel' in manifest):
            if 'baseline.py' not in manifest['files']:
                raise ValueError('Stock baseline module is missing from the verified package')
            try:
                baseline = load_baseline()
                stock = baseline.Stock()
                model = shared_preflight(manifest, stock)
                if 'trial_rootfs' in manifest:
                    roots = [item[5:] for item in stock.read('/proc/cmdline').split()
                             if item.startswith('root=')]
                    slots = {'/dev/mmcblk0p6': 'A', '/dev/mmcblk0p7': 'B'}
                    if len(roots) != 1 or roots[0] not in slots:
                        raise ValueError('Stock boot arguments do not identify one supported root slot')
                    shared_payloads(PACKAGE, manifest, slots[roots[0]])
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                raise ValueError(f'Shared kernel preflight failed: {error}') from error
            print(f'Shared kernel model preflight passed for {model}.')
            if args.preflight:
                return 0
        control = manifest.get('trial_kind') == 'stock-pair-control'
        if args.qualify_pair_recovery and not control:
            raise ValueError('Use a qualified stock-only control package')
        if args.start and control:
            raise ValueError('Stock-only control requires --qualify-pair-recovery; candidate boot is disabled')
        engine = stock_control(manifest) if control else workflow(manifest)
        descriptor = os.open(PACKAGE / 'kernel-test.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, 'w') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('Another kernel-test operation is running')
            if args.start or args.qualify_pair_recovery:
                return start(manifest, engine)
            if args.manual_recovery:
                return engine.report(PACKAGE, PACKAGE / 'state', manual_recovery=True)
            return engine.report(PACKAGE, PACKAGE / 'state')
    except (OSError, ValueError, KeyError, EOFError, subprocess.SubprocessError) as error:
        parser.exit(1, 'Kernel test stopped: ' + str(error) + '\n')


if __name__ == '__main__':
    sys.exit(main())
