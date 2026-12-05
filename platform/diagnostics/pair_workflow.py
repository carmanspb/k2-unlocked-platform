# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Guarded A-default Plus kernel/rootfs trial behind the kernel-test entry point.

Original selectors never change. Only the existing temporary one-shot handlers
are permitted, and both inactive payloads remain recoverable until final checks.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import uuid

import baseline
import pair_control as control
import pair_image
import pair_recovery
import pair_storage as storage
import pair_transaction as transaction
import workflow as legacy
from workflow import print_trial_result, trial_progress

PURPOSE = 'kernel-rootfs-compatibility-trial'
CANCEL = 'run boot_normal'
USB_ROLE = Path('/sys/bus/platform/devices/soc@3000000:usbc0@0/otg_role')


def require(value, message):
    storage.require(value, message)


def route(package, environment):
    value = legacy.read_json(package / 'pair-route.json')
    require(value.get('schema') == 1 and value.get('model') == 'k2-plus' and value.get('normal_slot') == 'A' and
            value.get('mechanism') == 'rtc-bootloader-one-shot' and value.get('updates') == legacy.UPDATES,
            'Missing qualified paired one-shot route')
    require(value.get('stock_one_shot_control_passed') is True and value.get('stock_power_cycle_control_passed') is True and
            isinstance(value.get('evidence_sha256'), str) and re.fullmatch('[0-9a-f]{64}', value['evidence_sha256']),
            'Stock one-shot and power-cycle controls must qualify the return route')
    expected = value.get('stock_boot_values', {})
    names = {'bootcmd', 'boot_normal', 'boot_partition', 'root_partition', 'boot_fastboot', 'setargs_nand', 'nand_root'}
    require(isinstance(expected, dict) and set(expected) == names and
            all(isinstance(item, str) and environment.get(key) == item for key, item in expected.items()),
            'Stock boot templates differ from the reviewed paired route')
    require(expected['boot_partition'] == 'bootA' and expected['root_partition'] == 'rootfsA' and
            bool(expected['nand_root']) and
            expected['setargs_nand'].split().count('root=${nand_root}') == 1,
            'Paired route must preserve the original normal root')
    evidence_path = package / 'pair-route-evidence.json'
    require(hashlib.sha256(evidence_path.read_bytes()).hexdigest() == value['evidence_sha256'], 'One-shot route evidence checksum differs')
    evidence = legacy.read_json(evidence_path)
    q = legacy.read_json(package / 'qualification.json')
    require(evidence.get('schema') == 1 and evidence.get('purpose') == 'stock-one-shot-recovery-control' and
            evidence.get('serial_number') == q['stock']['serial_number'] and evidence.get('normal_slot') == 'A' and
            evidence.get('stock_kernel_sha256') == q['stock']['kernel_sha256'] and
            evidence.get('stock_tree_fingerprint') == q['stock_tree_fingerprint'] and
            evidence.get('observed_stock_root') == q['stock']['root'] == '/dev/mmcblk0p6' and
            evidence.get('stock_boot_values') == expected, 'One-shot route evidence belongs to different stock inputs')
    require(all(evidence.get(key) is True for key in ('one_shot_boot_verified', 'request_consumed_verified',
                'normal_slot_unchanged', 'stock_power_cycle_return_verified', 'default_payloads_preserved')),
            'One-shot stock controls did not verify the required recovery properties')


def running_process_names():
    names = set()
    for path in Path('/proc').glob('[0-9]*/comm'):
        try:
            with path.open() as stream:
                name = stream.read(64).strip()
            if re.fullmatch('[A-Za-z0-9_.-]{1,15}', name):
                names.add(name)
        except OSError:
            pass  # Short-lived unrelated processes may disappear during capture.
    return names


def stock_services(package):
    names = legacy.read_json(package / 'qualification.json').get('required_stock_processes')
    require(isinstance(names, list) and 0 < len(names) <= 16 and
            all(isinstance(name, str) and re.fullmatch('[A-Za-z0-9_.-]{1,15}', name) for name in names) and
            len(set(names)) == len(names),
            'Missing reviewed stock service health requirements')
    running = running_process_names()
    require(set(names) <= running, 'Required stock services are not running; retain recovery state and retry when healthy')


def check_usb_host_role(read=None, paths=None):
    def read_attribute(path):
        with Path(path).open() as source:
            value = source.read(129)
        require(len(value) <= 128, 'Unexpected USB role attribute size')
        return value
    read = read or read_attribute
    paths = paths or (lambda: Path('/sys/class/udc').glob('*/state'))
    require(read(USB_ROLE).strip() == 'usb_host', 'Stock USB0 is not already in host mode; no role change is permitted')
    states = list(paths())
    require(len(states) <= 8, 'Unexpected stock gadget inventory')
    require(all(read(path).strip() in ('not attached', 'not-attached') for path in states),
            'A stock USB gadget is attached; do not boot a host-mode trial')


def payloads(package):
    release = legacy.read_json(package / 'release.json')
    qualification = legacy.read_json(package / 'qualification.json')
    require((package / 'boot.img').stat().st_size == legacy.SIZE, 'Paired boot image must be exactly one kernel slot')
    image = (package / 'boot.img').read_bytes()
    require(pair_image.valid_kernel_release(qualification.get('kernel_build')), 'Unknown paired kernel release')
    markers = qualification.get('required_markers', {})
    require(isinstance(markers, dict) and all(isinstance(name, str) and re.fullmatch('extra_[a-z0-9_]{1,48}', name) and
            isinstance(items, list) and 0 < len(items) <= 16 and
            all(isinstance(item, str) and 0 < len(item) <= 128 and item.isascii() and item.isprintable() for item in items)
            for name, items in markers.items()), 'Invalid extra paired evidence requirements')
    tools = legacy.slot_tools(package)
    tools.validate_guard(image)
    require(image[legacy.OFFSET:legacy.OFFSET + 16] == b'K2SLOTLOGv2'.ljust(16, b'\0') and
            not any(image[legacy.OFFSET + legacy.PAGE:]), 'Paired image needs an unused two-phase log guard')
    parsed = pair_image.validate(image)
    require(parsed['zimage_sha256'] == qualification.get('candidate_zimage_sha256') and
            parsed['appended_tree_sha256'] == qualification.get('candidate_tree_sha256'),
            'Paired image differs from the reviewed kernel/tree')
    expected = release['files']['boot.img']
    require(hashlib.sha256(image).hexdigest() == expected, 'Paired kernel checksum mismatch')
    rootfs = control.image_info(package)
    return {'bootB': {'path': package / 'boot.img', 'size': len(image), 'sha256': expected}, 'rootfsB': rootfs}


def owned_environment(state, observed):
    original = transaction.load(state, 'environment.json')
    if not (state / 'environment-intent.json').exists():
        require(observed == original, 'Boot environment changed before owned setup')
        return original
    require({k: v for k, v in observed.items() if k not in legacy.UPDATES} ==
            {k: v for k, v in original.items() if k not in legacy.UPDATES},
            'Unrelated boot environment changed; retain backups')
    for key, desired in legacy.UPDATES.items():
        allowed = {original.get(key), desired}
        if key == 'boot_fastboot' and (state / 'cancellation-intent.json').exists():
            allowed.add(CANCEL)
        require(observed.get(key) in allowed, 'Unowned temporary boot handler; retain backups')
    return original


def stock_tree_fingerprint():
    return baseline.tree_fingerprint(Path('/sys/firmware/fdt').read_bytes())


def guard(package, state, recovering=False):
    original = transaction.load(state, 'baseline.json')
    current = baseline.capture()
    environment = legacy.environment()
    before_env = owned_environment(state, environment)
    flag = legacy.FLAG.read_text().strip()
    require(flag == '0x0' or (flag == '0x5f' and (state / 'trial-requested.json').is_file() and
                            current['boot_id'] == original['boot_id']), 'Unowned or unconsumed one-shot state')
    normalized = copy.deepcopy(current)
    normalized['boot_settings']['boot_fastboot'] = before_env['boot_fastboot']
    # Only B's expected staged kernel hash may differ; the transaction guard
    # independently hashes/protects the complete original A pair.
    normalized['kernel_sha256']['bootB'] = original['kernel_sha256']['bootB']
    if recovering:
        # Restore safe inactive payloads even when a peripheral has not rebound.
        # Complete stock inventory/service health still gates final cleanup.
        normalized['bound_devices'] = original.get('bound_devices')
        if 'bound_devices' not in original:
            normalized.pop('bound_devices', None)
    require(baseline.compare(original, normalized)['status'] == 'passed', 'Original stock inventory changed; retain backups')
    qualification = legacy.read_json(package / 'qualification.json')
    require(stock_tree_fingerprint() == qualification['stock_tree_fingerprint'], 'Qualified stock hardware tree changed')
    mounted, held = storage.block_usage(baseline.Stock())
    layout = storage.qualify_layout(current['partitions'], qualification['stock']['partitions'], 'A',
                                    current['root'], normalized['boot_settings'], mounted, held)
    hashes = transaction.inventory_hashes()
    if not recovering:
        stock_services(package)
        check_usb_host_role()
    legacy.idle(package)
    return dict(normal_slot=layout['normal_slot'], serial_number=current['serial_number'],
                layout_sha256=layout['layout_sha256'], payload_sha256=hashes)


def restoration_proof(package, sample):
    q = legacy.read_json(package / 'qualification.json')
    pair_recovery.verify(legacy.read_json(package / 'pair-recovery.json'), sample, q['stock_mac'],
                         control.env_hashes(), hashlib.sha256((package / 'pair_transaction.py').read_bytes()).hexdigest())


def preflight(package, state):
    current = baseline.capture(include_regulatory=True)
    baseline.save(state / 'baseline.json', current)
    phase = 'stock-qualification'
    try:
        qualification = legacy.qualified_stock(package, current)
        if 'stock_regulatory' in qualification:
            phase = 'stock-regulatory'
            expected = qualification['stock_regulatory']
            observed = current.get('wifi_regulatory', {})
            require(isinstance(expected, dict) and set(expected) ==
                    {'country', 'ccode', 'revision', 'source', 'global_country'} and
                    observed.get('status') == 'resolved' and
                    observed.get('kernel', {}).get('global_country') == expected['global_country'] and
                    observed.get('selected') == {key: expected[key] for key in ('country', 'ccode', 'revision', 'source')},
                    'Active stock regulatory settings differ from the prepared private profile')
        phase = 'stock-services'
        stock_services(package)
        phase = 'stock-usb-role'
        check_usb_host_role()
        phase = 'package-location'
        control.check_location(package)
        phase = 'payloads'
        payloads(package)
        phase = 'boot-route'
        environment = legacy.environment()
        require(not any(key in environment for key in ('k2_diag_load', 'k2_diag_boot')), 'Existing temporary boot handlers')
        route(package, environment)
        transaction.save(state, 'environment.json', environment)
        phase = 'paired-restoration-proof'
        restoration_proof(package, guard(package, state))
        return dict(safe_to_trial=True, model=current['model'], serial_number=current['serial_number'],
                    mac_address=qualification['stock_mac'], kernel_build=qualification['kernel_build'])
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        transaction.save(state, 'blocked.json', {'phase': phase, 'type': type(error).__name__})
        return {'safe_to_trial': False}


def note_error(state, phase, error):
    if not (state / 'paired-error.json').exists():
        transaction.save(state, 'paired-error.json', {'phase': phase, 'type': type(error).__name__,
                                                     'errno': getattr(error, 'errno', None)})


def start(package, state, receipt):
    before = transaction.load(state, 'baseline.json')
    candidates = payloads(package)
    require(receipt.get('accepted') is True and receipt.get('purpose') == PURPOSE and
            receipt.get('serial_number') == before['serial_number'] and
            receipt.get('candidate_sha256') == candidates['bootB']['sha256'] and
            receipt.get('rootfs_candidate_sha256') == candidates['rootfsB']['sha256'], 'Consent does not match the paired trial')
    current_guard = lambda: guard(package, state)
    restoration_proof(package, current_guard())
    phase = 'backup'
    try:
        trial_progress('Backup: saving and verifying both inactive-slot payloads before writing.')
        transaction.prepare(state, current_guard)
        phase = 'staging'
        trial_progress('Staging: writing and verifying the inactive kernel and root filesystem.')
        transaction.stage(state, current_guard, candidates)
        staged = current_guard()
        transaction.save(state, 'paired-staged-hashes.json', staged)
        phase = 'boot-setup'
        transaction.save(state, 'environment-intent.json', {'updates': legacy.UPDATES})
        original_env = transaction.load(state, 'environment.json')
        legacy.set_environment(legacy.UPDATES)
        require(legacy.environment() == dict(original_env, **legacy.UPDATES), 'Temporary handler readback failed')
        require(current_guard() == staged, 'Payloads changed after staging; do not boot')
        transaction.save(state, 'trial-requested.json', {'requested': True})
        legacy.FLAG.write_text('bootloader\n')
        require(legacy.FLAG.read_text().strip() == '0x5f', 'Paired one-shot request readback failed')
        os.sync()
        try:
            print('One-time kernel/rootfs check requested. Reconnect after return and run --report.', flush=True)
        except (OSError, ValueError):
            # The request is durable; losing terminal output must not strand it.
            pass
        subprocess.Popen(['/sbin/reboot'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        note_error(state, phase, error)
        raise


def assessment(package, state, current):
    path = state / 'paired-assessment.json'
    if path.exists():
        return transaction.load(state, path.name)
    original = transaction.load(state, 'baseline.json')
    checks = {'trial_requested': (state / 'trial-requested.json').exists(),
              'pair_stage_verified': (state / 'pair-stage-verified.json').exists(),
              'new_stock_boot': current['boot_id'] != original['boot_id']}
    after = legacy.read_block(legacy.B, legacy.SIZE, 5)
    image = (package / 'boot.img').read_bytes()
    checks['outside_log_window_unchanged'] = after[:legacy.OFFSET + legacy.PAGE] == image[:legacy.OFFSET + legacy.PAGE]
    evidence = {}
    tools = legacy.slot_tools(package)
    for name, final in (('early', False), ('final', True)):
        try:
            raw = tools.recover_record(after, final=final)
            evidence[name] = raw.decode('utf-8', errors='replace')
        except ValueError:
            raw = b''
            evidence[name] = ''
        checks[name + '_record'] = bool(evidence[name])
        if not (state / (name + '.log')).exists():
            transaction.publish(state, name + '.log', raw)
    final = evidence['final']
    q = legacy.read_json(package / 'qualification.json')
    checks['expected_kernel'] = 'kernel-release-' + q['kernel_build'] in final
    checks['external_root_entered'] = 'minimal-linux-rootfs-entered' in evidence['early']
    checks['base_ready'] = 'minimal-linux-base-ready' in final
    checks['kernel_root_guard'] = 'K2 minimal root policy accepted read-only external root' in final
    checks['unique_init_entry'] = 'Run /usr/sbin/k2-minimal-init as init process' in final
    checks['read_only_rootfsB'] = 'VFS: Mounted root (squashfs filesystem) readonly on device 179:7' in final
    checks['return_requested'] = 'minimal-linux-reboot-requested' in final
    checks['no_kernel_fault_observed'] = bool(final) and not any(word in final for word in ('Kernel panic', 'Oops:', 'BUG:', 'WARNING: CPU:'))
    for name, markers in q.get('required_markers', {}).items():
        require(name not in checks, 'Required marker name shadows a core paired check')
        checks[name] = bool(markers) and all(marker in final for marker in markers)
    result = {'checks': checks, 'candidate_sha256': hashlib.sha256(image).hexdigest(),
              'rootfs_candidate_sha256': legacy.read_json(package / 'release.json')['files']['rootfs.squashfs'],
              'network_observations': {
                  name: marker in final.splitlines() for name, marker in (
                      ('regulatory_country_accepted', 'minimal-linux-regulatory-qualified'),
                      ('wifi_associated', 'minimal-linux-association-qualified'),
                      ('dhcp_configured', 'minimal-linux-dhcp-qualified'),
                      ('network_startup_completed', 'minimal-linux-network-qualified'),
                      ('ssh_daemon_started', 'minimal-linux-ssh-ready'))}}
    transaction.save(state, path.name, result)
    return result


def cleanup(state):
    allowed = {'baseline.json', 'consent.json', 'environment.json', 'blocked.json', 'paired-error.json',
               'pair-context.json', 'pair-stage-intent.json', 'pair-stage-verified.json', 'pair-write-bootB.json',
               'pair-write-rootfsB.json', 'pair-restore-intent.json', 'pair-restore-verified.json',
               'paired-staged-hashes.json', 'environment-intent.json', 'trial-requested.json',
               'cancellation-intent.json', 'paired-assessment.json', 'manual-recovery.json',
               'early.log', 'final.log', 'paired-finished.json', 'evidence-run.json'}
    transaction.state_directory(state)
    require(set(p.name for p in state.iterdir()) <= allowed | {'pair-backup'}, 'Unknown paired recovery state; cleanup stopped')
    marker = state / 'paired-finished.json'
    require(marker.is_file(), 'Durable restoration report required before cleanup')
    backup = state / 'pair-backup'
    paths = [p for p in state.iterdir() if p.name not in ('pair-backup', marker.name)]
    require(not backup.is_symlink(), 'Unsafe paired backup directory')
    if backup.exists():
        transaction.state_directory(backup)
        require(set(p.name for p in backup.iterdir()) <= {'bootB.backup', 'rootfsB.backup', 'verified.json'}, 'Unknown paired backup')
        paths += list(backup.iterdir())
    for path in paths + [marker]:
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600 and
                info.st_uid == os.geteuid() and info.st_nlink == 1, 'Unsafe paired cleanup file')
    for path in paths:
        path.unlink()
    if backup.exists():
        backup.rmdir()
    marker.unlink()
    state.rmdir()
    storage.sync_directory(state.parent)


def digest_json(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def stock_hash(sample):
    require(not sample.get('errors'), 'Cannot verify an incomplete stock inventory')
    value = {key: item for key, item in sample.items() if key not in ('boot_id', 'captured_at_utc', 'network', 'wifi_regulatory')}
    value['network_addresses'] = {name: fields.get('address') for name, fields in sample.get('network', {}).items()}
    return digest_json(value)


def retain_evidence(package, state):
    names = [name for name in ('early.log', 'final.log') if (state / name).is_file()]
    if not names:
        return False
    root = package / 'private-evidence'
    if not root.exists():
        root.mkdir(mode=0o700)
        storage.sync_directory(package)
    transaction.state_directory(root)
    journal = state / 'evidence-run.json'
    if not journal.exists():
        transaction.save(state, journal.name, {'id': uuid.uuid4().hex})
    run_id = transaction.load(state, journal.name).get('id')
    require(isinstance(run_id, str) and re.fullmatch('[0-9a-f]{32}', run_id), 'Invalid private evidence run')
    folder = root / run_id
    if not folder.exists():
        folder.mkdir(mode=0o700)
        storage.sync_directory(root)
    transaction.state_directory(folder)
    for name in names:
        source = state / name
        info = source.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_size <= 1024 * 1024 and info.st_nlink == 1 and
                info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o600,
                'Unsafe or oversized paired evidence')
        data = source.read_bytes()
        target = folder / name
        if target.exists() or target.is_symlink():
            info = target.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1 and
                    stat.S_IMODE(info.st_mode) == 0o600 and info.st_size <= 1024 * 1024 and target.read_bytes() == data,
                    'Private evidence changed')
        else:
            transaction.publish(folder, name, data)
    storage.sync_directory(folder)
    return True


def finish_cleanup(package, state, saved):
    if not saved.get('metadata_only'):
        require(stock_hash(baseline.capture()) == saved['stock_inventory_sha256'] and
                digest_json(legacy.environment()) == saved['environment_sha256'] and
                legacy.FLAG.read_text().strip() == '0x0', 'Stock changed after restoration; retain remaining private state')
        require(transaction.inventory_hashes() == saved['payload_sha256'], 'Restored payloads changed before cleanup')
        stock_services(package)
        check_usb_host_role()
        legacy.idle(package)
    if not any(state.iterdir()):
        state.rmdir()
        storage.sync_directory(package)
    else:
        cleanup(state)
    print_trial_result(saved['status'], not saved.get('metadata_only'))
    return 0 if saved['status'] == 'passed' else 1


def restore_and_assess_pair(package, state, original, manual_recovery):
    guard(package, state, recovering=True)
    if legacy.FLAG.read_text().strip() == '0x5f':
        if not (state / 'cancellation-intent.json').exists():
            transaction.save(state, 'cancellation-intent.json', {'route': CANCEL})
        before = legacy.environment()
        legacy.set_environment({'boot_fastboot': CANCEL})
        require(legacy.environment() == dict(before, boot_fastboot=CANCEL), 'Normal-boot cancellation readback failed')
        print('Unconsumed request now routes to original stock. Power-cycle, reconnect and run --report; backups retained.')
        return None, None
    current = baseline.capture()
    assessed = assessment(package, state, current)
    release = legacy.read_json(package / 'release.json')
    require(assessed['candidate_sha256'] == release['files']['boot.img'] and
            assessed['rootfs_candidate_sha256'] == release['files']['rootfs.squashfs'], 'Saved paired assessment differs from this package')
    trial_progress('Recovery: restoring the inactive slot and checking the original boot settings.')
    transaction.restore(state, lambda: guard(package, state, recovering=True))
    original_env = transaction.load(state, 'environment.json')
    guard(package, state, recovering=True)
    if legacy.environment() != original_env:
        legacy.set_environment({key: original_env.get(key) for key in legacy.UPDATES})
    require(legacy.environment() == original_env and legacy.FLAG.read_text().strip() == '0x0', 'Paired boot-state restoration failed')
    final_sample = guard(package, state, recovering=True)
    require(final_sample == transaction.load(state, 'pair-context.json'), 'Final paired restoration differs from original bytes')
    stock_services(package)
    check_usb_host_role()
    require(baseline.compare(original, baseline.capture())['status'] == 'passed', 'Stock services/inventory differ after restoration')
    checks = dict(assessed['checks'], original_pair_and_boot_state_restored=True)
    passed = all(checks.values()) and not manual_recovery and not (state / 'paired-error.json').exists()
    status = 'passed' if passed else 'inconclusive'
    if manual_recovery or not checks['outside_log_window_unchanged'] or (checks['final_record'] and not checks['no_kernel_fault_observed']):
        status = 'failed'
    if (state / 'cancellation-intent.json').exists() and not manual_recovery:
        status = 'cancelled'
    result = dict(schema=1, status=status, checks=checks, restoration_verified=True,
                  network_observations=assessed.get('network_observations', {}))
    return result, final_sample


def publish_pair_report(package, state, original, result, final_sample, manual_recovery):
    result.update(purpose=PURPOSE, serial_number=original.get('serial_number'),
                  mac_address=original.get('network', {}).get('wlan0', {}).get('address'),
                  acknowledgment=transaction.load(state, 'consent.json') if (state / 'consent.json').exists() else None,
                  manual_power_cycle_required=manual_recovery, automatic_return='not independently determined',
                  authenticated_wifi_ssh='not independently verified by this report',
                  scope='Kernel/rootfs boot and restoration; physical Wi-Fi SSH requires separate observed authentication evidence.',
                  privacy='Contains printer serial and MAC; no account credentials or recovery backups are included.')
    for name in ('blocked.json', 'paired-error.json'):
        if (state / name).exists():
            result[name.removesuffix('.json')] = transaction.load(state, name)
    control.atomic_json(package, 'report.json', result)
    if result['status'] != 'passed':
        result['private_evidence_retained'] = retain_evidence(package, state)
        if result['private_evidence_retained']:
            result['private_evidence_directory'] = 'private-evidence/' + transaction.load(state, 'evidence-run.json')['id']
        control.atomic_json(package, 'report.json', result)
        control.issue_zip(package)
    finished = {'stock_inventory_sha256': stock_hash(original) if final_sample else None,
                'environment_sha256': digest_json(transaction.load(state, 'environment.json')) if (state / 'environment.json').exists() else None,
                'payload_sha256': final_sample['payload_sha256'] if final_sample else {},
                'metadata_only': final_sample is None, 'status': result['status']}
    control.atomic_json(package, 'paired-restoration.json', finished)
    transaction.save(state, 'paired-finished.json', finished)
    cleanup(state)
    print_trial_result(result['status'], result.get('restoration_verified', False))
    return 0 if result['status'] == 'passed' else 1


def report(package, state, manual_recovery=False):
    if not state.exists():
        result = legacy.read_json(package / 'report.json')
        print_trial_result(result['status'], result.get('restoration_verified', False))
        return 0 if result['status'] == 'passed' else 1
    transaction.state_directory(state)
    transaction.discard_pending(state)
    if not any(state.iterdir()) and (package / 'paired-restoration.json').is_file():
        return finish_cleanup(package, state, legacy.read_json(package / 'paired-restoration.json'))
    if (state / 'paired-finished.json').exists():
        saved = transaction.load(state, 'paired-finished.json')
        # Cleanup may already have removed individual backup/journal files.
        # Never repeat partition writes; require a fresh stock verification.
        return finish_cleanup(package, state, saved)
    if manual_recovery and not (state / 'manual-recovery.json').exists():
        transaction.save(state, 'manual-recovery.json', {'power_cycle_required': True})
    manual_recovery = (state / 'manual-recovery.json').exists()
    original = transaction.load(state, 'baseline.json')
    if not (state / 'pair-stage-intent.json').exists():
        # Before deleting even a partial backup, prove all payloads still match
        # the independent hardware control. No stage intent means no owned write.
        if (state / 'pair-backup').exists():
            restoration_proof(package, guard(package, state))
        blocked = (state / 'blocked.json').exists() or (state / 'paired-error.json').exists()
        result = dict(schema=1, status='blocked' if blocked else 'cancelled', checks={})
        final_sample = None
    else:
        result, final_sample = restore_and_assess_pair(package, state, original, manual_recovery)
        if result is None:
            return 1
    return publish_pair_report(package, state, original, result, final_sample, manual_recovery)
