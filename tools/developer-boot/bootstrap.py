#!/usr/bin/env python3
"""Stage a reviewed developer image from original firmware on an A-default K2 Plus."""
# SPDX-License-Identifier: GPL-2.0-only
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys

sys.dont_write_bytecode = True

# The offline assembler places only the shared helpers beside this script.
if not Path(__file__).with_name('pair_storage.py').is_file():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'kernel-test/runtime'))

import baseline
import pair_control as control
import pair_image
import pair_recovery
import pair_storage as storage
import pair_transaction as transaction
import pair_workflow
import workflow as stock
from boot_spec import ARGS

PREFIX = Path('/mnt/UDISK/.k2-unlocked/developer-boot')
PAYLOADS = {'bootB': 'boot.img', 'rootfsB': 'rootfs.ext4'}
PROOFS = ('qualification.json', 'pair-route.json', 'pair-route-evidence.json', 'pair-recovery.json')
JOURNAL = 'developer-boot-intent.json'
require = storage.require


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(storage.CHUNK), b''):
            digest.update(chunk)
    return digest.hexdigest()


def ext4_image(image, size):
    image.seek(1024)
    sb = image.read(1024)
    require(len(sb) == 1024 and sb[56:58] == b'\x53\xef', 'Expected an ext4 image')
    shift = struct.unpack_from('<I', sb, 24)[0]
    blocks = struct.unpack_from('<I', sb, 4)[0]
    require(shift <= 2 and blocks << (10 + shift) == size, 'Ext4 image must occupy exactly the B rootfs')


def candidates(package, expected_manifest):
    path = package / 'developer-image.json'
    require(bool(re.fullmatch('[0-9a-f]{64}', expected_manifest)) and not path.is_symlink() and
            sha256(path) == expected_manifest, 'Developer image review digest differs')
    manifest = stock.read_json(path)
    require(manifest.get('schema') == 1 and manifest.get('model') == 'k2-plus' and
            manifest.get('profile') == 'developer-base' and manifest.get('stock_slot') == 'A',
            'Expected a reviewed A-default Plus developer base image')
    require(set(manifest['files']) == set(PAYLOADS.values()), 'Expected exactly the two B payloads')
    require(set(manifest['qualification']) == set(PROOFS) and all(
        not (package / name).is_symlink() and sha256(package / name) == manifest['qualification'][name]
        for name in PROOFS), 'Private qualifications differ from the reviewed bundle')
    result = {}
    for name, filename in PAYLOADS.items():
        image = package / filename
        size = storage.PAYLOADS[name][1]
        expected = manifest['files'][filename]
        with os.fdopen(transaction.source_open(image, size, expected), 'rb') as source:
            if name == 'bootB':
                pair_image.validate(source.read(), command_line=ARGS)
            else:
                ext4_image(source, size)
        result[name] = (image, size, expected)
    return result


def payload_hash(name):
    with os.fdopen(storage.block_open(name), 'rb') as stream:
        return storage.stream_digest(stream, storage.PAYLOADS[name][1])


def verify_stock(package, original_env=None, *, request_flag='0x0'):
    current = baseline.capture()
    env = stock.environment()
    if original_env is not None:
        other = {key: value for key, value in env.items() if key not in stock.UPDATES}
        require(other == {key: value for key, value in original_env.items() if key not in stock.UPDATES},
                'An unowned boot environment change prevents cleanup')
        for key, value in stock.UPDATES.items():
            allowed = [original_env.get(key), value]
            if key == 'boot_fastboot':
                allowed.append(pair_workflow.CANCEL)
            require(env.get(key) in allowed, 'An unowned one-shot handler prevents cleanup')
        current['boot_settings']['boot_fastboot'] = original_env['boot_fastboot']
    qualification = stock.qualified_stock(package, current, allow_inactive_changes=True, request_flag=request_flag)
    mounted, held = storage.block_usage(baseline.Stock())
    layout = storage.qualify_layout(current['partitions'], qualification['stock']['partitions'], 'A',
                                    current['root'], current['boot_settings'], mounted, held)
    require(all(current['partitions']['mmcblk0p' + str(storage.PAYLOADS[name][0])]['ro'] == '0'
                for name in PAYLOADS), 'Inactive partition is read-only')
    return current, env, layout


def inventory():
    """Describe stock A without turning observations into a recovery proof."""
    current = baseline.capture()
    require(not current['errors'], 'Stock inventory is incomplete')
    flag = stock.FLAG.read_text().strip()
    require(flag == '0x0', 'A one-shot request is already pending')
    mounted, held = storage.block_usage(baseline.Stock())
    partitions = current['partitions']
    # This checks the supported slot geometry only. A reviewed partition map
    # and recovery evidence remain mandatory for the write path.
    layout = storage.qualify_layout(partitions, partitions, 'A', current['root'],
                                    current['boot_settings'], mounted, held)
    udisk = [name for name, fields in partitions.items() if fields.get('label') == 'UDISK']
    require(len(udisk) == 1, 'Expected a unique UDISK partition')
    hashes = transaction.inventory_hashes()
    environment_hashes = control.env_hashes()
    tree = pair_workflow.stock_tree_fingerprint()
    require(all(hashes[name] == current['kernel_sha256'][name] for name in ('bootA', 'bootB')) and
            stock.FLAG.read_text().strip() == flag, 'Boot state changed during inventory')
    return dict(schema=1, purpose='developer-boot-observation', recovery_qualified=False,
                model=current['model'], kernel=current['kernel'], serial_number=current['serial_number'],
                root=current['root'], layout=layout, partitions=partitions, udisk=udisk[0],
                payload_sha256=hashes, boot_environment_sha256=environment_hashes,
                stock_tree_fingerprint=tree)


def check_bundle(package, digest):
    require(not os.path.lexists(package / JOURNAL), 'Existing developer transaction requires cleanup')
    images = candidates(package, digest)
    current, env, layout = verify_stock(package)
    require(not set(stock.UPDATES).difference({'boot_fastboot'}).intersection(env),
            'Existing temporary boot handlers')
    pair_workflow.route(package, env)
    proof = stock.read_json(package / 'pair-recovery.json')
    hashes = transaction.inventory_hashes()
    sample = dict(normal_slot='A', serial_number=current['serial_number'],
                  layout_sha256=layout['layout_sha256'], payload_sha256=hashes)
    pair_recovery.verify(proof, sample, stock.read_json(package / 'qualification.json')['stock_mac'],
                         control.env_hashes(), sha256(Path(transaction.__file__)))
    return images, current, env, layout, hashes


def arm(package, digest):
    images, current, env, layout, hashes = check_bundle(package, digest)
    original = {name: hashes[name] for name in ('bootA', 'rootfsA')}
    transaction.save(package, JOURNAL, {'environment': env, 'original': original,
                                        'layout': layout, 'serial_number': current['serial_number']})

    def guard(expected_env):
        fresh, actual, geometry = verify_stock(package, env if expected_env != env else None)
        require(actual == expected_env and geometry == layout and
                fresh['serial_number'] == current['serial_number'], 'Stock state changed during staging')

    for name, (image, size, expected) in images.items():
        guard(env)
        try:
            transaction.write_payload(name, 'A', image, size, expected)
        except (OSError, ValueError) as error:
            raise ValueError('Slot B staging failed. Leave B unused and retain the developer journal.') from error
    for name, expected in original.items():
        require(payload_hash(name) == expected, 'Original Slot A payload changed')
    for name, (_, _, expected) in images.items():
        require(payload_hash(name) == expected, 'Staged Slot B readback changed')
    guard(env)
    stock.set_environment(stock.UPDATES)
    guard(dict(env, **stock.UPDATES))
    stock.FLAG.write_text('bootloader\n')
    require(stock.FLAG.read_text().strip() == '0x5f', 'One-shot request readback failed')
    os.sync()


def recover_environment(package, *, cancel=False):
    saved = transaction.load(package, JOURNAL)
    request = '0x5f' if cancel else '0x0'
    current, environment, layout = verify_stock(package, saved['environment'], request_flag=request)
    require(current['serial_number'] == saved['serial_number'] and layout == saved['layout'],
            'Developer transaction belongs to different stock storage')
    for name in ('bootA', 'rootfsA'):
        require(payload_hash(name) == saved['original'][name], 'Original Slot A payload changed')
    if cancel:
        stock.set_environment({'boot_fastboot': pair_workflow.CANCEL})
        require(stock.environment() == dict(environment, boot_fastboot=pair_workflow.CANCEL),
                'Normal-boot cancellation readback failed')
        os.sync()
        return
    stock.set_environment({key: saved['environment'].get(key) for key in stock.UPDATES})
    require(stock.environment() == saved['environment'], 'Stock boot environment readback differs')
    (package / JOURNAL).unlink()
    storage.sync_directory(package)
    os.sync()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--inventory', action='store_true', help='Print a private read-only observation from stock A')
    action.add_argument('--check', metavar='REVIEWED_MANIFEST_SHA256',
                        help='Check a staged private bundle and stock recovery evidence without writing')
    action.add_argument('--overwrite-slot-b', metavar='REVIEWED_MANIFEST_SHA256',
                        help='Destroy existing B kernel/rootfs contents and arm one manual boot')
    action.add_argument('--cleanup-on-a', action='store_true', help='Restore the temporary boot handlers on stock A')
    action.add_argument('--cancel-on-a', action='store_true', help='Route an unconsumed one-shot back to A')
    args = parser.parse_args()
    try:
        require(os.geteuid() == 0, 'Run from the original firmware as root')
        if args.inventory:
            print(json.dumps(inventory(), indent=2, sort_keys=True))
            return
        package = Path(__file__).absolute().parent
        transaction.state_directory(PREFIX.parent)
        transaction.state_directory(PREFIX)
        control.check_location(package, PREFIX)
        if args.check is not None:
            check_bundle(package, args.check)
            print('Read-only bundle and recovery checks passed. No one-time request was armed.')
            return
        options = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
        with os.fdopen(os.open(package / 'developer-boot.lock', options, 0o600), 'rb') as lock:
            info = os.fstat(lock.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1 and
                    stat.S_IMODE(info.st_mode) == 0o600, 'Unsafe developer lock file')
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.cleanup_on_a:
                recover_environment(package)
                print('Stock boot handlers restored. Slot B still holds the developer image.')
            elif args.cancel_on_a:
                recover_environment(package, cancel=True)
                print('The pending boot now routes to stock A. Run /sbin/reboot when ready.')
            else:
                arm(package, args.overwrite_slot_b)
                print('Slot B is armed for one boot. Run /sbin/reboot when ready.')
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, 'Developer bootstrap stopped: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
