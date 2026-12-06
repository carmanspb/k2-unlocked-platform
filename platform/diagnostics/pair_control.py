# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Stock-only pair recovery control, invoked only through kernel-test.

Never boots a candidate, changes boot settings/flags, restarts services or
commands actuators. Qualification and backups bind every write to this printer.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import zipfile

import baseline
import pair_storage as storage
import pair_transaction as transaction
import workflow as legacy

PURPOSE = 'stock-paired-recovery-control'


def require(value, message):
    storage.require(value, message)


def check_location(package, approved_parent=Path('/mnt/UDISK/k2-unlocked')):
    package = transaction.state_directory(package)
    require(package.is_relative_to(approved_parent), 'Stock control must use its approved private UDISK directory')
    qualification = legacy.read_json(package / 'qualification.json')
    entries = [fields for fields in qualification['stock']['partitions'].values() if fields.get('label') == 'UDISK']
    require(len(entries) == 1, 'Missing qualified shared storage device')
    device = entries[0]['dev'].split(':')
    require(len(device) == 2 and all(part.isdigit() for part in device) and
            package.stat().st_dev == os.makedev(*map(int, device)), 'Control directory is not on the qualified UDISK filesystem')


def env_hashes():
    return {name: hashlib.sha256(legacy.read_block('/dev/mmcblk0p' + str(minor), 1024 * 1024, minor)).hexdigest()
            for name, minor in (('env', 2), ('env-redund', 3))}


def guard(package, state, recovering=False, env_reference=None):
    current = baseline.capture()
    qualification = legacy.qualified_stock(package, current, allow_inactive_changes=recovering)
    mounted, held = storage.block_usage(baseline.Stock())
    layout = storage.qualify_layout(current['partitions'], qualification['stock']['partitions'],
                                    qualification['normal_slot'], current['root'], current['boot_settings'], mounted, held)
    expected_env = transaction.load(state, 'control-env.json') if env_reference is None else env_reference
    require(env_hashes() == expected_env, 'Boot environment changed; retain recovery backups')
    hashes = transaction.inventory_hashes()
    # Hashing can take time on stock hardware; sample motion/heaters again last.
    legacy.idle(package)
    return dict(normal_slot=layout['normal_slot'], serial_number=current['serial_number'],
                layout_sha256=layout['layout_sha256'], payload_sha256=hashes)


def image_info(package):
    image = package / 'rootfs.squashfs'
    with image.open('rb') as stream:
        header = stream.read(96)
    size = image.stat().st_size
    require(len(header) == 96 and header[:4] == b'hsqs' and struct.unpack_from('<2H', header, 28) == (4, 0),
            'Control requires a SquashFS v4 rootfs image')
    used = struct.unpack_from('<Q', header, 40)[0]
    require(96 <= used <= size <= storage.PAYLOADS['rootfsB'][1], 'Control rootfs does not fit the inactive slot')
    release = legacy.read_json(package / 'release.json')
    expected = release['files']['rootfs.squashfs']
    require(storage.file_digest(image, size) == expected, 'Control rootfs checksum mismatch')
    return {'path': image, 'size': size, 'sha256': expected}


def preflight(package, state):
    original = baseline.capture(include_regulatory=True)
    baseline.save(state / 'baseline.json', original)
    try:
        storage_state = storage.PAYLOADS
        require(set(storage_state) == {'bootA', 'bootB', 'rootfsA', 'rootfsB'}, 'Incomplete payload map')
        qualification = legacy.qualified_stock(package, original)
        check_location(package)
        image_info(package)
        baseline.save(state / 'control-env.json', env_hashes())
        mounted, held = storage.block_usage(baseline.Stock())
        storage.qualify_layout(original['partitions'], qualification['stock']['partitions'],
                               qualification['normal_slot'], original['root'], original['boot_settings'], mounted, held)
        return {'safe_to_trial': True, 'model': original['model'], 'serial_number': original['serial_number'],
                'mac_address': qualification['stock_mac'], 'kernel_build': original['kernel']}
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        baseline.save(state / 'blocked.json', {'reason': str(error)})
        return {'safe_to_trial': False}


def start(package, state, receipt):
    original = transaction.load(state, 'baseline.json')
    require(receipt.get('accepted') is True and receipt.get('purpose') == PURPOSE and
            receipt.get('serial_number') == original['serial_number'], 'Consent does not authorize this stock-only control')
    require(baseline.compare(original, baseline.capture())['status'] == 'passed', 'Stock state changed after preflight')
    image = image_info(package)
    require(receipt.get('rootfs_candidate_sha256') == image['sha256'], 'Consent does not match the control payload')
    current_guard = lambda: guard(package, state)
    phase = 'backup'
    try:
        context = transaction.prepare(state, current_guard)
        names = storage.pair(context['normal_slot'])
        require(names == ('bootB', 'rootfsB'), 'This hardware control qualifies only the A-default configuration')
        backup = state / 'pair-backup/bootB.backup'
        candidates = {'bootB': {'path': backup, 'size': storage.PAYLOADS['bootB'][1],
                                'sha256': context['payload_sha256']['bootB']}, 'rootfsB': image}
        # Prove a real rootfs change, rather than writing identical bytes.
        with os.fdopen(storage.block_open('rootfsB'), 'rb') as stream:
            digest = hashlib.sha256()
            remaining = image['size']
            while remaining:
                data = stream.read(min(storage.CHUNK, remaining))
                require(bool(data), 'Truncated original rootfs prefix')
                digest.update(data)
                remaining -= len(data)
        require(digest.hexdigest() != image['sha256'], 'Control rootfs matches the original; no changed-byte recovery test')
        phase = 'staging'
        transaction.stage(state, current_guard, candidates)
    except (OSError, ValueError) as error:
        if not (state / 'control-error.json').exists():
            transaction.save(state, 'control-error.json', {'phase': phase, 'type': type(error).__name__,
                                                          'errno': getattr(error, 'errno', None)})
        raise
    return report(package, state)


def atomic_json(package, name, value):
    pending = package / ('.' + name + '.pending')
    if pending.exists() or pending.is_symlink():
        info = pending.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1 and
                stat.S_IMODE(info.st_mode) == 0o600, 'Unsafe incomplete report file')
        pending.unlink()
    baseline.save(pending, value)
    os.replace(pending, package / name)
    storage.sync_directory(package)


def check_proof(package, state, proof):
    require(proof.get('schema') == 1 and proof.get('purpose') == PURPOSE, 'Invalid stock control proof')
    current = guard(package, state, recovering=True, env_reference=proof['boot_environment_sha256'])
    require(all(current[key] == proof[key] for key in ('normal_slot', 'serial_number', 'layout_sha256', 'payload_sha256')),
            'Restored proof does not match current printer bytes; retain backups')


def cleanup(state):
    files = {'baseline.json', 'control-env.json', 'consent.json', 'blocked.json', 'control-error.json',
             'pair-context.json', 'pair-stage-intent.json', 'pair-stage-verified.json',
             'pair-write-bootB.json', 'pair-write-rootfsB.json', 'pair-restore-intent.json',
             'pair-restore-verified.json', 'control-restoration-complete.json'}
    require(set(path.name for path in state.iterdir()) <= files | {'pair-backup'}, 'Unknown private state; cleanup stopped')
    backup = state / 'pair-backup'
    require(not backup.is_symlink(), 'Unsafe recovery backup directory')
    if backup.exists() or (state / 'pair-context.json').exists() or (state / 'pair-stage-intent.json').exists():
        require((state / 'control-restoration-complete.json').is_file(), 'Restoration proof required before backup cleanup')
    if backup.exists():
        transaction.state_directory(backup)
        require(set(path.name for path in backup.iterdir()) <= {'bootB.backup', 'rootfsB.backup', 'verified.json'},
                'Unknown recovery backup; cleanup stopped')
    paths = [path for path in state.iterdir() if path.is_file() and path.name != 'control-restoration-complete.json']
    if backup.exists():
        paths += list(backup.iterdir())
    for path in paths:
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1 and
                stat.S_IMODE(info.st_mode) == 0o600, 'Unsafe cleanup entry')
    for path in paths:
        path.unlink()
    if backup.exists():
        backup.rmdir()
    marker = state / 'control-restoration-complete.json'
    if marker.exists():
        marker.unlink()
    state.rmdir()
    storage.sync_directory(state.parent)


def issue_zip(package):
    pending = package / '.issue.zip.pending'
    if pending.exists() or pending.is_symlink():
        info = pending.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1 and
                stat.S_IMODE(info.st_mode) == 0o600, 'Unsafe incomplete issue ZIP')
        pending.unlink()
    with zipfile.ZipFile(pending, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(package / 'report.json', 'report.json')
    pending.chmod(0o600)
    with pending.open('rb') as stream:
        os.fsync(stream.fileno())
    os.replace(pending, package / 'issue.zip')
    storage.sync_directory(package)


def finish(package, state, proof, receipt, manual_recovery):
    report_data = {'schema': 1, 'purpose': PURPOSE, 'status': 'passed' if proof['qualified'] else 'inconclusive',
                   'scope': 'Inactive data staging/restoration on stock; no candidate boot, Wi-Fi or kernel compatibility qualification.',
                   'serial_number': proof['serial_number'], 'mac_address': proof['mac_address'],
                   'acknowledgment': receipt, 'restoration_verified': True,
                   'stock_inventory_unchanged': True, 'manual_power_cycle_reported': manual_recovery,
                   'privacy': 'Contains printer serial and MAC. Review before sharing; no recovery backups or account data included.'}
    if (state / 'control-error.json').exists():
        report_data['error'] = transaction.load(state, 'control-error.json')
    atomic_json(package, 'pair-recovery.json', proof)
    atomic_json(package, 'report.json', report_data)
    if not proof['qualified']:
        issue_zip(package)
    if not (state / 'control-restoration-complete.json').exists():
        transaction.save(state, 'control-restoration-complete.json', {'proof': proof, 'receipt': receipt,
                                                                     'manual_recovery': manual_recovery})
    cleanup(state)
    print('Stock-only paired recovery control: ' + report_data['status'])
    print('Original payloads and boot state verified. No candidate boot was requested.')
    print('Report contains machine serial/MAC; review before sharing.')
    return 0 if proof['qualified'] else 1


def report_unstarted_control(package, state, original):
    blocked = (state / 'blocked.json').exists()
    result = {'schema': 1, 'purpose': PURPOSE, 'status': 'blocked' if blocked else 'cancelled',
              'serial_number': original.get('serial_number'),
              'mac_address': original.get('network', {}).get('wlan0', {}).get('address'),
              'scope': 'No inactive payload write or candidate boot was requested.',
              'privacy': 'Contains machine identifiers; review before sharing.'}
    if blocked:
        result['preflight'] = transaction.load(state, 'blocked.json')
    atomic_json(package, 'report.json', result)
    if blocked:
        issue_zip(package)
    cleanup(state)
    print('Stock-only control: ' + result['status'] + '; no payloads were written.')
    return 1


def report_blocked_control(package, state, original):
    reason = transaction.load(state, 'blocked.json') if (state / 'blocked.json').exists() else {'reason': 'No staging intent; control not run'}
    result = {'schema': 1, 'purpose': PURPOSE, 'status': 'blocked', 'preflight': reason,
              'serial_number': original.get('serial_number'),
              'mac_address': original.get('network', {}).get('wlan0', {}).get('address'),
              'scope': 'No candidate boot requested; private backup state retained.'}
    if (state / 'control-error.json').exists():
        result['error'] = transaction.load(state, 'control-error.json')
    atomic_json(package, 'report.json', result)
    issue_zip(package)
    print('Stock-only control blocked or not started. Private state retained for review.')
    return 1


def report(package, state, manual_recovery=False):
    if not state.exists():
        saved = legacy.read_json(package / 'report.json')
        print('Recorded stock-only recovery result: ' + saved['status'])
        return 0 if saved['status'] == 'passed' else 1
    transaction.state_directory(state)
    transaction.discard_pending(state)
    if not any(state.iterdir()) and (package / 'pair-recovery.json').is_file():
        check_proof(package, state, legacy.read_json(package / 'pair-recovery.json'))
        state.rmdir()
        storage.sync_directory(package)
        return report(package, state, manual_recovery)
    completed = state / 'control-restoration-complete.json'
    if completed.exists():
        saved = transaction.load(state, completed.name)
        check_proof(package, state, saved['proof'])
        return finish(package, state, saved['proof'], saved['receipt'], manual_recovery or saved['manual_recovery'])
    original = transaction.load(state, 'baseline.json')
    entries = {path.name for path in state.iterdir()}
    if entries <= {'baseline.json', 'control-env.json', 'consent.json', 'blocked.json'}:
        return report_unstarted_control(package, state, original)
    if not (state / 'pair-stage-intent.json').exists():
        return report_blocked_control(package, state, original)
    samples = []
    def current_guard():
        sample = guard(package, state, recovering=True)
        samples[:] = [sample]
        return sample
    try:
        transaction.restore(state, current_guard)
    except (OSError, ValueError) as error:
        if not (state / 'control-error.json').exists():
            transaction.save(state, 'control-error.json', {'phase': 'restoration', 'type': type(error).__name__,
                                                          'errno': getattr(error, 'errno', None)})
        raise
    current = baseline.capture()
    require(baseline.compare(original, current)['status'] == 'passed', 'Stock inventory differs after recovery; retain backups')
    sample = samples[-1]  # Transaction's final full-payload readback, not a new scan.
    original_env = transaction.load(state, 'control-env.json')
    require(env_hashes() == original_env, 'Boot environment changed after recovery; retain backups')
    legacy.idle(package)
    proof = dict(sample, schema=1, purpose=PURPOSE, qualified=(state / 'pair-stage-verified.json').is_file() and not (state / 'control-error.json').exists(),
                 mac_address=current['network']['wlan0']['address'], boot_environment_sha256=original_env,
                 transaction_source_sha256=hashlib.sha256((package / 'pair_transaction.py').read_bytes()).hexdigest())
    return finish(package, state, proof, transaction.load(state, 'consent.json'), manual_recovery)
