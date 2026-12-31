# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Stock CLI adapter for a physically qualified shared-image trial."""
import datetime
import http.client
import io
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
import time
import zipfile

import baseline
import kernel_test
import pair_storage as storage
import pair_transaction as transaction
import shared_transaction
import root_slot_evidence
import report_recommendation
import stock_helpers as stock_workflow
from progress_display import KEEP_STAGED_REPORT_STAGES, REPORT_STAGES, announce

ASSESSMENT = 'initial-hardware.json'
ASSESSMENT_PENDING = '.kernel-test-' + ASSESSMENT + '.pending'
PURPOSE = 'shared-kernel-compatibility-trial'
BOOT_STATE = 'boot-state-before-restore.json'
STAGING_DIAGNOSTICS = 'staging-diagnostics.json'
RECOVERY_TIMING = 'recovery-timing.json'
STOCK_PIN_LIMIT = 6144


def inputs(package):
    package = transaction.state_directory(package)
    test_directory = Path('/mnt/UDISK/k2-unlocked/kernel-test')
    storage.require(package in (test_directory, test_directory / 'bundle'),
                    'Shared trials require the default private UDISK installation')
    release = stock_workflow.read_json(package / 'release.json')
    stock = baseline.Stock()
    model = kernel_test.shared_preflight(release, stock)
    storage.require(model in release.get('trial_models', []), 'This bundle does not offer a trial for this model')
    return release, model, (package / 'stock-boot-template').read_text().rstrip('\n')


def stock_boot_command(args):
    command, *parameters = args
    name = Path(command).name
    storage.require(name in ('fw_printenv', 'fw_setenv'), 'Unexpected boot environment command')
    path = next((candidate for candidate in (Path('/usr/sbin') / name, Path('/usr/bin') / name)
                 if candidate.is_file()), None)
    storage.require(path is not None, 'Stock boot environment tool is unavailable')
    return subprocess.run([str(path), *parameters], check=True, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=12).stdout


def check_stock_storage(package, partitions):
    labels = storage.validate_partition_map(partitions)
    expected_starts = {'bootA': '94208', 'bootB': '126976', 'rootfsA': '159744', 'rootfsB': '774144'}
    storage.require(all(partitions[labels[label]]['start'] == start for label, start in expected_starts.items()),
                    'Unsupported stock slot offsets')
    storage.require('UDISK' in labels, 'Missing stock UDISK partition')
    udisk = partitions[labels['UDISK']]
    info = Path('/dev', labels['UDISK']).lstat()
    device = os.makedev(*map(int, udisk['dev'].split(':')))
    storage.require(stat.S_ISBLK(info.st_mode) and info.st_rdev == device == package.stat().st_dev,
                    'Trial installation is outside the stock UDISK filesystem')


def report_port(package):
    try:
        port = stock_workflow.read_json(package / 'qualification.json').get('moonraker_port', 7125)
        return port if type(port) is int and port in (7125, 7126) else None
    except FileNotFoundError:
        return 7125
    except (OSError, ValueError, AttributeError, TypeError, RecursionError):
        return None


def running_mcu_versions(package):
    return baseline.local_mcu_versions(report_port(package))


RS485_GROUPS = baseline.RS485_GROUPS
stock_rs485 = baseline.stock_rs485


stock_peripherals = baseline.stock_peripherals


def collect_devices(stock, nodes, devices):
    for node in nodes[:64]:
        try:
            device = {'path': str(node.resolve(strict=True))}
            if (node / 'driver').is_symlink():
                device['driver'] = (node / 'driver').resolve(strict=True).name
            devices.append(device)
            for attr in ('modalias', 'idVendor', 'idProduct', 'bcdDevice', 'devpath', 'speed'):
                if (node / attr).is_file():
                    device[attr] = stock.read(str(node / attr), 128)
        except (OSError, ValueError, RuntimeError):
            continue


def record_stock_radio_inventory(stock, nodes, devices, result):
    """Only a readable complete inventory can support a not-applicable verdict."""
    try:
        roots = [stock.paths('/sys/bus/sdio/devices'), stock.paths('/sys/class/net')]
        if not all(len(paths) == 1 and paths[0].is_dir() and os.access(paths[0], os.R_OK | os.X_OK)
                   for paths in roots):
            return
        with os.scandir(roots[0][0]) as entries:
            names = sorted(entry.name for entry in entries)
        with os.scandir(roots[1][0]) as entries:
            interfaces = [entry.name for entry in entries]
        if names != sorted(node.name for node in nodes):
            return
    except (OSError, ValueError, RuntimeError, TypeError):
        return
    result['stock_wlan0'] = 'present' if 'wlan0' in interfaces else 'absent'
    result['sdio_inventory_complete'] = (len(nodes) == len(devices) <= 64 and
                                           all(re.fullmatch(r'sdio:c[0-9a-fA-F]{2}v[0-9a-fA-F]{4}d[0-9a-fA-F]{4}',
                                                            device.get('modalias', '')) for device in devices))


def stock_hardware(stock):
    """Best-effort diagnostics, separate from the recovery identity."""
    result = {}
    for key, command, pattern in (
            ('firmware', ['fw_printenv', '-n', 'version'], r'V?[0-9.]{3,32}'),
            ('structure', ['/usr/bin/keybox', '-r', 'struct_ver'], r'(?:\[sst\] )?struct_ver = ([0-9]{1,3})'),
            ('board', ['/usr/bin/keybox', '-r', 'board'], r'(?:\[sst\] )?board = (CR[A-Z0-9]{6,24})')):
        try:
            match = re.fullmatch(pattern, stock.command(command).strip())
            if match:
                result[key] = match.groups()[0] if match.groups() else match.group()
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    for bus in ('sdio', 'usb', 'i2c'):
        devices = []
        result[bus] = devices
        try:
            nodes = stock.paths('/sys/bus/' + bus + '/devices/*')
        except OSError:
            continue
        collect_devices(stock, nodes, devices)
        if bus == 'sdio':
            record_stock_radio_inventory(stock, nodes, devices, result)
    # Older baseline modules lack the optional installer inventory.
    if hasattr(baseline, 'hardware_details'):
        details = baseline.optional_detail(lambda: baseline.hardware_details(stock))
        if isinstance(details, dict):
            result['details'] = details
    # Keep the optional inventory well below the 16 KiB transaction limit.
    while len(json.dumps(result, indent=2)) > 8192:
        largest = max(('usb', 'i2c', 'sdio'), key=lambda bus: len(result[bus]))
        if not result[largest]:
            break
        result[largest].pop()
        result['truncated'] = True
    return result


def guard(package, state, model, *, inventory=True, names=None):
    stock = baseline.Stock()
    current = baseline.capture(stock, hash_boot=False)
    original = transaction.load(state, 'shared-stock.json')
    expected = original['stock']
    storage.require(not current['errors'] and all(current[key] == expected[key]
                    for key in ('model', 'compatible', 'kernel', 'partitions')),
                    'Running stock firmware or geometry changed since preflight')
    check_stock_storage(package, current['partitions'])
    storage.require(current['serial_number'] == original['serial_number'],
                    'Trial state belongs to a different printer')
    current_model = kernel_test.shared_preflight(stock_workflow.read_json(package / 'release.json'), stock)
    storage.require(current_model == model, 'Stock model changed during the trial')
    mounted, held = storage.block_usage(stock)
    layout = storage.qualify_layout(current['partitions'], expected['partitions'],
                                    original['normal_slot'], current['root'],
                                    current['boot_settings'], mounted, held)
    storage.require(baseline.tree_fingerprint(Path('/sys/firmware/fdt').read_bytes())
                    == expected['tree_fingerprint'], 'Stock hardware tree changed')
    sample = dict(normal_slot=layout['normal_slot'], serial_number=current['serial_number'],
                  layout_sha256=layout['layout_sha256'])
    if inventory:
        signatures = transaction.inventory_hashes(progress=stock_workflow.trial_progress, names=names)
        storage.require(signatures.get('boot' + layout['normal_slot']) == expected['active_boot_sha256'],
                        'Original boot payload changed')
        sample['payload_sha256'] = signatures
    return sample


def check_logging_parent(package):
    transaction.state_directory(package.parent)
    if package.name == 'bundle':
        transaction.state_directory(package.parent.parent)


def clear_consumed_developer_route(boot, config, stock, normal, values):
    mounted, held = storage.block_usage(baseline.Stock())
    storage.qualify_layout(stock['partitions'], stock['partitions'], normal, stock['root'], values, mounted, held)
    restored = boot['clear_saved_developer_boot'](normal, normal, command=stock_boot_command,
                                                 config=config, runtime='/tmp')
    stock_workflow.trial_progress('Cleared a consumed developer boot handler.')
    return restored


def stock_pin_evidence(package):
    if not (package / 'k2-pin-evidence').is_file():
        return 'pin-evidence=unavailable (legacy bundle)\n'
    try:
        output = subprocess.run([str(package / 'k2-pin-evidence')], check=True,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=4).stdout
        if len(output) > STOCK_PIN_LIMIT:
            return 'pin-evidence=unavailable (output exceeded bound)\n'
        return output.decode('ascii')
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return 'pin-evidence=unavailable (collector failed)\n'


def preserve_stock_pin_evidence(record, text):
    """Keep critical display data first, trim only trailing optional evidence."""
    record['pin_evidence'] = text
    if len(json.dumps(record, indent=2, sort_keys=True).encode()) <= 16000:
        return
    rows = text.splitlines()
    while rows:
        rows.pop()
        record['pin_evidence'] = '\n'.join(rows) + '\npin-evidence=truncated (journal bound)\n'
        if len(json.dumps(record, indent=2, sort_keys=True).encode()) <= 16000:
            return
    record['pin_evidence'] = 'pin-evidence=unavailable (journal bound)\n'


def preflight(package, state):
    release, model, template = inputs(package)
    boot = runpy.run_path(str(package / 'boot-selection.py'))
    config = package / 'fw_env.config'
    boot['verify_devices'](config)
    config_values = boot['environment'](command=stock_boot_command, config=config)
    normal = boot['selected'](config_values)
    stock = baseline.capture()
    inactive = storage.pair(normal)[0][-1]
    storage.require(not stock['errors'], 'Incomplete stock baseline: ' + ', '.join(stock['errors']))
    check_stock_storage(package, stock['partitions'])
    if config_values.get('boot_fastboot') != boot['STOCK_FASTBOOT'] or any(
            key in config_values for key in boot['STOCK_RUN_KEYS']):
        config_values = clear_consumed_developer_route(boot, config, stock, normal, config_values)
    boot['one_shot_route'](config_values, inactive, 'compatibility-' + model, template, stock_run=True)
    snapshot = {key: stock[key] for key in ('model', 'compatible', 'kernel', 'partitions')}
    snapshot['active_boot_sha256'] = stock['kernel_sha256']['boot' + normal]
    snapshot['tree_fingerprint'] = baseline.tree_fingerprint(Path('/sys/firmware/fdt').read_bytes())
    storage.require(boot['RTC_FLAG'].read_text().strip() == '0x0',
                    'Unexpected stock one-time boot state')
    record = {'serial_number': stock['serial_number'], 'hardware': stock_hardware(baseline.Stock()),
              'normal_slot': normal, 'stock': snapshot, 'environment_sha256': boot['environment_digest'](config_values)}
    preserve_stock_pin_evidence(record, stock_pin_evidence(package))
    transaction.save(state, 'shared-stock.json', record)
    stock_workflow.trial_progress('Verifying the stock firmware and slot layout before asking for approval…')
    # The launcher already checked both candidate files. The first full
    # partition inventory belongs after consent, immediately before backup.
    guard(package, state, model, inventory=False)
    return dict(safe_to_trial=True, normal_slot=normal, model=model, serial_number=stock['serial_number'],
                mac_address=stock['network']['wlan0']['address'], kernel_build=release['kernel']['release'])


def reuse_preflight(package, state):
    """Read-only checks before asking to replace a previously staged trial."""
    release, model, _ = inputs(package)
    state = transaction.state_directory(state)
    original = transaction.load(state, 'shared-stock.json')
    request = transaction.load(state, 'shared-trial-request.json')
    context = transaction.checked_sample(transaction.load(state, 'pair-context.json'))
    storage.require(request.get('slot') == storage.pair(original['normal_slot'])[0][-1] and
                    request.get('mode') == 'compatibility-' + model and
                    context['normal_slot'] == original['normal_slot'] and
                    (state / 'pair-backup').is_dir() and
                    transaction.load(state, 'pair-stage-verified.json') == {'verified': True} and
                    (state / 'pair-stage-intent.json').is_file() and
                    not any((state / name).exists() or (state / name).is_symlink() for name in
                            ('pair-restore-intent.json', 'pair-restore-verified.json', 'pair-next-stage-intent.json')),
                    'A completed staged trial and its original backups are required')
    boot = runpy.run_path(str(package / 'boot-selection.py'))
    config = package / 'fw_env.config'
    boot['verify_devices'](config)
    storage.require(boot['RTC_FLAG'].read_text().strip() == '0x0', 'A one-time boot request is still active')
    values = boot['environment'](command=stock_boot_command, config=config)
    storage.require(boot['selected'](values) == original['normal_slot'], 'Original slot is no longer the default')
    transaction.guard_context(state, lambda: guard(package, state, model))
    stock = baseline.Stock()
    mac = stock.read('/sys/class/net/wlan0/address').strip()
    return dict(safe_to_trial=True, normal_slot=original['normal_slot'], model=model, serial_number=original['serial_number'],
                mac_address=mac, kernel_build=release['kernel']['release'])


def prepare_reuse(package, state):
    _, model, template = inputs(package)
    original = transaction.load(state, 'shared-stock.json')
    request = transaction.load(state, 'shared-trial-request.json')
    intent = transaction.load(state, 'shared-boot-intent.json')
    storage.require((intent['slot'], intent['mode']) == (request['slot'], request['mode']) and
                    intent['environment_sha256'] == original['environment_sha256'],
                    'Previous boot intent does not match the original trial')
    boot = runpy.run_path(str(package / 'boot-selection.py'))
    config = package / 'fw_env.config'
    boot['verify_devices'](config)
    # A prior report may already have cleared the handler. The same recovery
    # helper verifies either state against the immutable original fingerprint.
    boot['restore_one_shot'](intent, template, command=stock_boot_command, config=config, runtime=str(state))
    stock_workflow.trial_progress('Previous temporary handler cleared. The original slot remains the default.')
    for name in (ASSESSMENT, ASSESSMENT_PENDING, 'pair-stage-verified.json', 'consent.json', 'shared-boot-intent.json', 'shared-trial-request.json',
                 STAGING_DIAGNOSTICS, BOOT_STATE, RECOVERY_TIMING, root_slot_evidence.JOURNAL,
                 shared_transaction.STAGED_RESULT, 'shared-trial-result.json',
                 *('pair-write-' + item + '.json' for item in storage.pair(original['normal_slot'])),
                 *root_slot_evidence.FILES, *('.' + name + '.tmp' for name in root_slot_evidence.FILES)):
        path = state / name
        if not path.exists() and not path.is_symlink():
            continue
        info = path.lstat()
        storage.require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1,
                        'Unexpected previous trial file: ' + name)
        path.unlink()
    storage.sync_directory(state)


def arm_trial(package, state, original, candidates, boot, config, template, started, timings,
              progress, check_boot_settings, slot, mode):
    # Record only the arguments the trial owns. Stock bootargs can contain identifiers.
    transaction.save(state, STAGING_DIAGNOSTICS, {
        'trial_slot': slot,
        'payloads': {name: item['sha256'] for name, item in candidates.items()},
        'intended_boot_arguments': {
            'root': '/dev/mmcblk0p' + {'A': '6', 'B': '7'}[slot],
            'rootfstype': 'squashfs', 'init': '/sbin/init', 'rdinit': '/init',
        },
        'seconds_before_arming': round(time.monotonic() - started, 2),
        **timings,
    })
    check_logging_parent(package)
    check_boot_settings()
    progress('Reserving a small evidence area in the test slot…')
    root_slot_evidence.reserve(state, original['normal_slot'], candidates['rootfs' + slot])
    progress('Saving and reading back the one-time boot request…')
    boot['arm_one_shot'](slot, mode, template,
                         lambda intent: transaction.save(state, 'shared-boot-intent.json', intent),
                         command=stock_boot_command, config=config, runtime=str(state), stock_run=True)


def start(package, state, receipt, *, reuse_staged=False):
    started = time.monotonic()
    timings = {}
    progress = stock_workflow.trial_progress
    release, model, template = inputs(package)
    original = transaction.load(state, 'shared-stock.json')
    storage.require(receipt.get('accepted') is True and receipt.get('purpose') == PURPOSE
                    and receipt.get('serial_number') == original['serial_number']
                    and receipt.get('model') == model and receipt.get('kernel_build') == release['kernel']['release']
                    and receipt.get('candidate_sha256') == release['kernel']['sha256']
                    and receipt.get('rootfs_candidate_sha256') == release['files']['rootfs.squashfs'],
                    'Consent does not match the shared candidate pair')
    boot = runpy.run_path(str(package / 'boot-selection.py'))
    config = package / 'fw_env.config'
    boot['verify_devices'](config)
    storage.require(boot['environment_digest'](boot['environment'](command=stock_boot_command, config=config)) == original['environment_sha256'],
                    'Stock boot environment changed after preflight')
    candidates = kernel_test.shared_payloads(package, release, original['normal_slot'])

    def check_boot_settings():
        storage.require(boot['RTC_FLAG'].read_text().strip() == '0x0' and
                        boot['environment_digest'](boot['environment'](command=stock_boot_command, config=config)) == original['environment_sha256'],
                        'Stock boot environment or one-time request changed')

    def check(*, names=None):
        check_logging_parent(package)
        sample = guard(package, state, model, names=names)
        check_boot_settings()
        return sample

    def arm(slot, mode):
        arm_trial(package, state, original, candidates, boot, config, template, started, timings,
                  progress, check_boot_settings, slot, mode)

    if model == 'k2':
        baseline.base_trial_profile(baseline.Stock())
    command = baseline.Stock().read('/proc/cmdline').split()
    storage.require(baseline.panel_model(command, base=model == 'k2') == model, 'Panel changed before staging')
    panel = next((arg[7:] for arg in command if arg.startswith('lcm_id=')), '')
    if not panel and model == 'k2-plus':
        panel = 'gc9503cv_ue_480_800'
    shared_transaction.start(state, check, candidates,
                             model, release['kernel']['release'], arm, progress=progress, timings=timings,
                             reuse_staged=reuse_staged, panel=panel, selected_guard=check)
    progress('One-time boot request verified.')
    progress('Restarting the printer now.')
    subprocess.Popen(['/sbin/reboot'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return 0


def wifi_description(status, description):
    return {
        'registered-down': 'Registered; no connection attempted',
        'secondary-missing': 'Expected secondary SDIO function missing',
        'module-load-failed': 'Driver module failed to load',
        'bind-or-registration-failed': 'Driver binding or interface registration failed',
        'interface-unexpected-up': 'Interface unexpectedly active',
        'probe-error': 'Probe did not complete',
        'probe-evidence-incomplete': 'Radio identity evidence unavailable',
        'radio-identity-mismatch': 'Registered radio differs from the stock radio',
        'probe-timeout': 'Probe timed out',
        'firmware-unavailable': 'Matching stock radio files unavailable',
        'no-radio': 'No SDIO radio detected',
        'enumeration-failed': 'Stock radio did not enumerate in the trial',
        'not-applicable-no-radio': 'Not applicable: no radio detected in stock or trial',
        'unsupported': 'Unrecognized SDIO radio',
        'ambiguous': 'Ambiguous SDIO radio',
    }.get(status, description)


def touch_description(result, checks):
    reason = result.get('touch_skip_reason')
    if reason == 'display-unavailable':
        return 'Skipped: display not verified'
    if reason == 'input-unavailable':
        return 'Skipped: compatible touch input unavailable'
    count = result.get('touch_targets')
    if count == 0:
        return 'No target taps registered'
    if count is not None:
        return f'{count}/5 target taps registered'
    return 'Not recorded' if checks.get('boot') == 'passed' else 'Not run'


def show_report_checks(result, restored, emphasize, output):
    checks = {'default_slot': 'passed', 'inactive_slot': 'passed' if restored else 'unknown'}
    if result.get('reason') == 'shared-kernel-startup-confirmed':
        checks.update(dict.fromkeys(('boot', 'kernel_version', 'device_tree', 'test_filesystem', 'evidence_log'),
                                    'passed'))
    checks.update(result.get('checks', {}))
    labels = {
        'stock_preflight': 'Printer model and boot setup',
        'staged': 'Test files staged and verified in the inactive slot',
        'boot': 'Test environment started with a RAM workspace',
        'kernel_version': 'K2 Unlocked kernel started',
        'test_filesystem': 'Test filesystem mounted read-only',
        'device_tree': 'Correct device tree selected',
        'wifi_registration': 'Wi-Fi driver and interface registration (no connection)',
        'chamber_camera': 'Chamber camera captured 30 frames at 1080p or 720p',
        'panel': 'LCD driver enabled for ' + (result.get('panel') or 'unidentified panel'),
        'display_readback': 'Framebuffer readback (not optical output)',
        'touchscreen_found': 'Touchscreen found',
        'touchscreen': 'Touchscreen input verified',
        'udisk': 'Printer storage (UDISK)',
        'kernel_log': 'Kernel log checked for startup faults',
        'evidence_log': 'System behavior and startup evidence logs saved',
    }
    markers = {'passed': ('✓', 'Passed'), 'failed': ('X', 'Failed'), 'unknown': ('–', 'Unverified'),
               'not-applicable': ('–', 'Not applicable')}
    for key, label in labels.items():
        if key == 'kernel_log' and not result.get('verdict_policy'):
            continue
        if key == 'display_readback' and not result.get('verdict_policy') and key not in checks:
            continue
        outcome = checks.get(key, 'unknown')
        mark, description = markers[outcome]
        line_status = 'inconclusive' if outcome in ('unknown', 'not-applicable') else outcome
        if key == 'boot' and outcome == 'unknown' and result['reason'] in (
                'missing-trial-evidence', 'startup-not-confirmed'):
            line_status, description = result['status'], 'Could not confirm'
        if key == 'touchscreen' and outcome == 'unknown':
            description = touch_description(result, checks)
        if key == 'wifi_registration':
            description = wifi_description(result.get('wifi_status'), description)
        output('  ' + emphasize(f'{mark} {label} ({description})', line_status))
    if checks['default_slot'] == 'passed' and checks['inactive_slot'] == 'passed':
        output('Original default boot slot preserved. Inactive slot restored and verified.')
    if result.get('test_slot_kept'):
        output('The slot you started from remains the default. Temporary boot handler cleared.')
        output('The test image and its backups were kept. Run --report to restore the test slot.')


def describe_buses(hw, lines, value):
    for bus in ('sdio', 'usb', 'i2c'):
        found = set()
        for node in hw.get(bus, []):
            alias = node.get('modalias', '')
            if bus == 'usb':
                identity = node.get('idVendor', '') + ':' + node.get('idProduct', '')
                if re.fullmatch(r'[0-9a-fA-F]{4}:[0-9a-fA-F]{4}', identity):
                    identity += ' rev ' + value(node.get('bcdDevice'))
                elif re.fullmatch(r'usb:v[0-9A-F]{4}p[0-9A-F]{4}.*', alias):
                    identity = alias[5:9] + ':' + alias[10:14]
                else:
                    continue
            elif re.fullmatch(r'sdio:c[0-9a-fA-F]{2}v[0-9a-fA-F]{4}d[0-9a-fA-F]{4}|i2c:[a-zA-Z0-9_.-]{1,48}', alias):
                identity = alias
            else:
                continue
            location = shared_transaction.device_location(node.get('path', ''))
            if bus == 'usb' and node.get('speed') in ('1.5', '12', '480', '5000', '10000'):
                location += ' ' + node['speed'] + ' Mbps'
            found.add(identity + ' (' + value(node.get('driver')) + ')' + location)
        lines.append('Stock ' + bus.upper() + ': ' + (', '.join(sorted(found)) or 'unknown'))


def describe_hardware_devices(hw, lines, value):
    details = hw.get('details', {})
    if 'Running kernel' in details:
        lines.append('Stock kernel: ' + value(details['Running kernel']))
    for label, detail in baseline.assessment_fields(details).get('Storage', {}).items():
        lines.append('Stock ' + label + ': ' + detail)
    compatible = details.get('Device tree compatible', '')
    if re.fullmatch(r'[a-zA-Z0-9_,. +-]{1,360}', compatible):
        lines.append('Stock device tree compatible: ' + compatible)
    describe_buses(hw, lines, value)
    if hw.get('truncated'):
        lines.append('Partial device inventory')


def describe_trial_sdio(result, lines, label):
    roles = {'required Wi-Fi primary', 'required Wi-Fi secondary',
             'Bluetooth, not required for Wi-Fi', 'not evaluated by Wi-Fi check', 'unclassified'}
    for device in result.get('trial_sdio', []):
        address, alias, driver = (device.get(key, '') for key in ('address', 'alias', 'driver'))
        role, expected = device.get('role'), device.get('expected_driver')
        if not (re.fullmatch(r'mmc[0-9]{1,2}:[0-9a-fA-F]{4}:[1-7]', address)
                and re.fullmatch(r'sdio:c[0-9a-fA-F]{2}v[0-9a-fA-F]{4}d[0-9a-fA-F]{4}', alias)
                and re.fullmatch(r'[A-Za-z0-9_.-]{1,40}', driver) and role in roles):
            continue
        expectation = (', expected ' + expected if expected in ('brcmfmac', 'aicwf_sdio', 'aicbsp_sdio') else '')
        lines.append(f'{label} SDIO {address}: {alias} driver={driver} ({role}{expectation})')


def trial_devices(result, lines):
    devices = result.get('trial_devices', [])
    if not devices:
        return
    stage = result.get('trial_inventory_stage')
    settled = stage == 'settled'
    label = 'Trial' if settled else 'Initial trial'
    if not settled:
        lines.append('Initial trial device observations only; final binding state unverified.'
                     if stage == 'initial-only' else 'Earlier trial device observations; final binding state unverified.')
    describe_trial_sdio(result, lines, label)
    for device in devices:
        if device.startswith('sdio:') and result.get('trial_sdio'):
            continue
        if re.fullmatch(r'[A-Za-z0-9:._+-]{1,100} driver=[A-Za-z0-9_.-]{1,40}'
                        r'(?: at (?:mmc[0-9]{1,2}:[0-9a-fA-F]{4}:[1-7]|[0-9a-fA-F]{6,8}\.usb/[0-9.]{1,20}(?: interface [0-9]{1,2}\.[0-9]{1,2})?|[0-9]{1,3}-[0-9a-f]{4}))?', device):
            if device.lower() == 'usb:v32e6p9221 driver=uvcvideo at 4200000.usb/1.2':
                lines.append(f'{label} nozzle camera: 32e6:9221 at 4200000.usb/1.2, uvcvideo bound, capture untested')
            else:
                lines.append(label + ' ' + device)


def hardware_summary(result, snapshot=None):
    """Render the same two sections for live output and archive replay."""
    lines = []
    show_report(result, output=lines.append, snapshot=snapshot)
    return lines


def describe_usb_irq(result, lines):
    evidence = result.get('usb_irq')
    if not isinstance(evidence, dict):
        return  # Archives from older checkers retain their existing rendering.
    fallback = evidence.get('global_fallback_exponent')
    lines.append('Trial EHCI global fallback: ' + (f'{125 << fallback} µs (exponent {fallback})' if type(fallback) is int and 0 <= fallback <= 6 else 'unverified'))
    controllers = evidence.get('controllers', [])
    if not isinstance(controllers, list) or not controllers:
        lines.append('Trial USB IRQ moderation and camera-interval counters: not recorded.')
        return
    for row in controllers:
        if not isinstance(row, dict):
            continue
        address = row.get('controller', '')
        if not isinstance(address, str) or not re.fullmatch(r'[0-9a-f]{6,8}\.usb', address):
            continue
        prefix = f'Trial EHCI {address}: '
        marker = row.get('camera_marker')
        marker = marker if marker in ('present', 'absent') else 'unknown'
        exponent = row.get('dt_threshold_exponent')
        state = row.get('dt_threshold_state', 'unknown')
        configured = f'{125 << exponent} µs' if type(exponent) is int and 0 <= exponent <= 6 else (state if state in ('absent', 'invalid') else 'unknown')
        selected = row.get('boot_selected_us')
        selected = f'{selected} µs' if selected in (125, 250, 500, 1000, 2000, 4000, 8000) else 'unknown'
        bus = row.get('root_hub_bus')
        bus = str(bus) if type(bus) is int and 0 < bus <= 999 else 'unknown'
        lines.append(prefix + f'chamber marker {marker}, root hub bus {bus}; DT configured {configured}, driver selected at boot {selected}; live register not read.')
        interval = row.get('camera_interval', {})
        if not isinstance(interval, dict):
            interval = {}
        count, elapsed, rate, irq = (interval.get(key) for key in ('interrupts', 'elapsed_ms', 'interrupts_per_second', 'irq'))
        if (type(count) is int and count >= 0 and type(elapsed) is int and elapsed > 0
                and type(rate) in (int, float) and rate >= 0 and type(irq) is int and irq >= 0):
            lines.append(prefix + f'IRQ {irq}, {count} interrupts in {elapsed / 1000:.2f} s ({rate:.2f}/s) during chamber-camera check (all controller traffic).')
        else:
            lines.append(prefix + 'camera-interval IRQ rate unverified.')


def trial_details(result, output):
    lines = []
    checkpoint = shared_transaction.CHECKPOINTS.get(result.get('last_checkpoint'))
    if checkpoint:
        lines.append('Last startup checkpoint: ' + checkpoint)
    if result.get('touch_targets') in range(6):
        lines.append(f"Touch targets: {result['touch_targets']}/5")
    beeper = result.get('beeper', {})
    if isinstance(beeper, dict):
        capability = beeper.get('capability')
        if capability == 'unavailable':
            lines.append('Buzzer: supported native device not detected; sound not tested.')
        elif capability in ('pwm-beeper', 'gpio-beeper'):
            lines.append(f'Buzzer: {capability} detected; audible output not independently verified.')
            cues, targets = beeper.get('cue_commands'), beeper.get('touch_targets')
            if type(cues) is int and type(targets) is int and 0 <= cues <= targets <= 5:
                lines.append(f'Buzzer commands delivered: {cues}/{targets} successful touch targets.')
    device = result.get('chamber_device', '')
    if re.fullmatch(r'chamber-usb=[0-9a-fA-F]{4}:[0-9a-fA-F]{4} rev=[0-9a-fA-F]{4} mode=h264-(720|1080)p15', device):
        lines.append('Chamber port 4101000.usb/1 (480 Mbps): ' + device)
    capture = result.get('chamber_capture', '')
    if re.fullmatch(r'uvc-capture-summary [0-9]{1,3} frames [0-9]{1,6} errors [0-9]{1,6} ms', capture):
        lines.append(capture)
    describe_usb_irq(result, lines)
    trial_devices(result, lines)
    for line in lines:
        output(line)


def legacy_assessment(result):
    """Use only archived evidence for older trials, never the current printer."""
    hw = result.get('stock_hardware', {})
    lines = ['', '================ HARDWARE ASSESSMENT ================',
             'Partial assessment from an earlier report.']
    def value(item):
        return item if isinstance(item, str) and re.fullmatch(r'[a-zA-Z0-9_.+-]{1,96}', item) else 'unknown'
    for field in ('firmware', 'board', 'structure'):
        lines.append('Stock ' + field + ': ' + value(hw.get(field)))
    describe_hardware_devices(hw, lines, value)
    for key, name in (('mcu', 'Main MCU'), ('mcu nozzle_mcu', 'Nozzle MCU')):
        version = value(result.get('connected_mcu_versions', {}).get(key))
        if version != 'unknown':
            lines.append(name + ' (Klipper): ' + version)
    cached = result.get('stock_mcu_versions', {})
    if isinstance(cached, dict):
        for key, label in (('mcu0', 'Main MCU'), ('noz0', 'Nozzle MCU'), ('bed0', 'Bed MCU'),
                           ('extruder', 'Extruder motor')):
            if key in cached:
                lines.append(label + ' (stock cache): ' + value(cached[key]))
    for key, label in (('main_cam', 'Chamber camera'), ('sub_cam', 'Nozzle camera')):
        camera = result.get(key)
        if isinstance(camera, dict):
            fields = [value(camera[k]) for k in ('manufactory', 'cur_version') if k in camera]
            if fields:
                lines.append(label + ' (stock cache): ' + ', '.join(fields))
    for group in RS485_GROUPS:
        versions = result.get('stock_rs485', {}).get(group, [])
        if versions:
            lines.append(group + ' (stock scan): ' + ', '.join(map(value, versions)))
    return lines + ['============== END HARDWARE ASSESSMENT ==============']


def save_assessment(state, snapshot):
    """Record the pre-boot scan independently of recovery and boot eligibility."""
    if not isinstance(snapshot, dict):
        return
    try:
        transaction.save(state, ASSESSMENT, validated_assessment(snapshot))
    except (OSError, ValueError, TypeError):
        stock_workflow.trial_progress('Could not save the hardware assessment. The kernel test can continue.')


def read_assessment(state):
    try:
        return validated_assessment(transaction.load(state, ASSESSMENT))
    except (ValueError, OSError, TypeError, RecursionError):
        return {}


def validated_assessment(snapshot):
    if not isinstance(snapshot, dict):
        return {}
    return {key: value for group in baseline.assessment_fields(snapshot).values() for key, value in group.items()}


def report_inventory(result):
    snapshot = validated_assessment(result.get('initial_assessment'))
    rows = []
    for node in result.get('stock_hardware', {}).get('sdio', []):
        alias, driver = node.get('modalias', ''), node.get('driver', 'unbound')
        location = shared_transaction.device_location(node.get('path', ''))
        if (re.fullmatch(r'sdio:c[0-9a-fA-F]{2}v[0-9a-fA-F]{4}d[0-9a-fA-F]{4}', alias)
                and re.fullmatch(r'[A-Za-z0-9_.-]{1,40}', driver) and location.startswith(' at mmc')):
            rows.append(alias + ' (' + driver + ')' + location)
    if snapshot and rows:
        snapshot['SDIO'] = ', '.join(sorted(set(rows)))
    return snapshot


def show_report(result, *, restored=False, color=False, output=None, snapshot=None):
    if output is None:
        output = stock_workflow.trial_progress
    colors = {'passed': '32', 'failed': '31', 'inconclusive': '38;5;208'}

    def emphasize(text, status):
        return f'\033[{colors[status]}m{text}\033[0m' if color else text

    output('--- Hardware report ---')
    output('=============== KERNEL COMPATIBILITY ================')
    if result.get('model') in ('k2-plus', 'k2-pro', 'k2'):
        output('Printer: ' + {'k2-plus': 'K2 Plus', 'k2-pro': 'K2 Pro', 'k2': 'K2'}[result['model']])
    status = result['status']
    output('Kernel compatibility result: ' + emphasize(status.upper(), status))
    if result.get('kernel'):
        output('Tested kernel: ' + result['kernel'])
    reasons = {
        'missing-trial-evidence': 'Test environment startup could not be confirmed. No startup logs were recorded.',
        'startup-not-confirmed': 'The startup log did not confirm that the test environment started.',
        'invalid-trial-arguments': 'The test environment started but rejected the boot arguments.',
        'incomplete-trial-evidence': 'The startup log is missing some required checks.',
        'unsafe-trial-evidence': 'The startup log could not be verified.',
        'trial-not-requested': 'A test boot was never requested.',
        'trial-fault-observed': 'The startup log reported a kernel fault.',
        'device-tree-not-verified': 'The test could not verify the expected device tree.',
        'udisk-not-verified': 'The printer storage check could not be completed.',
        'panel-not-verified': 'The enabled LCD profile could not be matched to the stock panel.',
        'display-not-verified': 'Framebuffer readback failed or was not verified.',
        'chamber-camera-failed': 'The required chamber camera capture failed.',
        'chamber-camera-unverified': 'The required chamber camera capture was not verified.',
        'wifi-registration-failed': 'The required Wi-Fi driver binding or interface registration failed.',
        'wifi-registration-unverified': 'Wi-Fi driver binding and interface registration were not verified.',
        'touch-not-verified': 'Visible display output and touchscreen input were not confirmed.',
        'touchscreen-not-found': 'The test kernel did not find a touchscreen input device.',
        'trial-identity-mismatch': 'The startup log reported an unexpected kernel or test slot.',
    }
    if result.get('reason') in reasons and not (
            result['reason'] == 'udisk-not-verified' and result.get('checks', {}).get('udisk') == 'failed'):
        prefix = emphasize('X', 'failed') + ' ' if status == 'failed' else ''
        output(prefix + reasons[result['reason']])
    show_report_checks(result, restored or result.get('stock_restored') is True, emphasize, output)
    trial_details(result, output)
    output('============= END KERNEL COMPATIBILITY ==============')
    if snapshot is None:
        snapshot = report_inventory(result)
    for line in baseline.inventory_lines(snapshot) if snapshot else legacy_assessment(result):
        output(line)
    for line in report_recommendation.report_footer(result):
        output(line)


def results_directory(package):
    return (package.parent if package.name == 'bundle' else package) / 'results'


def capture_boot_state(state, boot, config, original, template):
    try:
        transaction.load(state, BOOT_STATE)
    except FileNotFoundError:
        pass
    else:
        return

    snapshot = {'default_slot_before_trial': original['normal_slot']}
    try:
        request = transaction.load(state, 'shared-trial-request.json')
    except FileNotFoundError:
        request = {}
    slot = request.get('slot') if isinstance(request, dict) else None
    snapshot['trial_slot'] = slot if slot in ('A', 'B') else None
    try:
        flag = boot['RTC_FLAG'].read_text().strip()
        snapshot['rtc_request'] = {'0x0': 'clear', '0x5f': 'set'}.get(flag, 'unexpected')
    except OSError:
        snapshot['rtc_request'] = 'unavailable'
    try:
        values = boot['environment'](command=stock_boot_command, config=config)
    except (OSError, ValueError, subprocess.SubprocessError):
        snapshot['boot_environment'] = 'unavailable'
    else:
        matches_stock = boot['environment_digest'](values) == original['environment_sha256']
        snapshot['boot_environment'] = 'matches-stock' if matches_stock else 'changed'
        snapshot['temporary_route_matches_request'] = False
        if not matches_stock and snapshot['trial_slot']:
            stock = dict(values, boot_fastboot=boot['STOCK_FASTBOOT'])
            for key in boot['STOCK_RUN_KEYS']:
                stock.pop(key, None)
            if boot['environment_digest'](stock) == original['environment_sha256']:
                try:
                    route = boot['one_shot_route'](stock, snapshot['trial_slot'], request.get('mode'),
                                                  template, stock_run=True)
                except ValueError:
                    pass
                else:
                    snapshot['temporary_route_matches_request'] = values == dict(stock, **route)
    transaction.save(state, BOOT_STATE, snapshot)


def build_results_archive(state, result, kernel, serial):
    result = dict(result, kernel=kernel)
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as bundle:
        summary = []
        show_report(result, output=summary.append)
        bundle.writestr(zipfile.ZipInfo('summary.txt'), '\n'.join(summary) + '\n',
                        compress_type=zipfile.ZIP_DEFLATED)
        archived_result = dict(result, kernel=kernel)
        archived_result.pop('udisk_mount', None)
        assessment = archived_result.pop('initial_assessment', None)
        if assessment:
            bundle.writestr(zipfile.ZipInfo(ASSESSMENT), json.dumps(assessment, sort_keys=True))
        bundle.writestr(zipfile.ZipInfo('result.json'),
                        json.dumps(archived_result, indent=2, sort_keys=True) + '\n',
                        compress_type=zipfile.ZIP_DEFLATED)
        try:
            pin_evidence = transaction.load(state, 'shared-stock.json').get('pin_evidence')
        except (FileNotFoundError, ValueError):
            pin_evidence = None
        if isinstance(pin_evidence, str) and len(pin_evidence.encode()) <= STOCK_PIN_LIMIT:
            bundle.writestr(zipfile.ZipInfo('stock-pin-evidence.txt'), pin_evidence,
                            compress_type=zipfile.ZIP_DEFLATED)
        for name in (BOOT_STATE, STAGING_DIAGNOSTICS, RECOVERY_TIMING):
            try:
                diagnostics = transaction.load(state, name)
            except FileNotFoundError:
                continue
            bundle.writestr(zipfile.ZipInfo(name), json.dumps(diagnostics, indent=2, sort_keys=True) + '\n')
        for name, options in (('startup.log', {}), ('early-startup.log', {'early': True}),
                              ('device-tree-checkpoint.log', {'device_tree': True})):
            try:
                log = shared_transaction.read_evidence(state, **options)
            except (OSError, ValueError):
                continue
            if not log:
                continue
            log = re.sub(rb'(?im)^.*(?:kernel command line|command line):.*$', b'[boot arguments omitted]', log)
            log = re.sub(re.escape(serial.encode()), b'[serial omitted]', log, flags=re.IGNORECASE)
            log = re.sub(rb'(?i)(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', b'[MAC omitted]', log)
            log = re.sub(
                rb'(?im)^(?:udisk=|read-only UDISK mount:|ext4 superblock:|'
                rb'UDISK needs stock filesystem recovery:|evidence-write-failed=.* reason=journal|'
                rb'[^\n]*EXT4-fs[^\n]*(?:journal|recovery))[^\n]*\n?',
                b'', log,
            )
            bundle.writestr(zipfile.ZipInfo(name), log, compress_type=zipfile.ZIP_DEFLATED)
    content = data.getvalue()
    return content


def save_results(package, state, result, kernel, serial):
    kept = result.get('test_slot_kept') is True
    if kept:
        storage.require(result.get('temporary_handler_cleared') is True and
                        result.get('checks', {}).get('default_slot') == 'passed',
                        'Original default and temporary handler cleanup must verify before saving results')
    else:
        storage.require(result.get('stock_restored') is True, 'Stock restoration must verify before saving results')
    storage.require(re.fullmatch(r'[0-9A-Fa-f]{14}', serial), 'Invalid saved serial number')
    storage.require(re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-k2unlocked-[0-9]+\.[0-9]+\.[0-9]+', kernel),
                    'Invalid kernel release for the report')
    journal = shared_transaction.STAGED_RESULT if kept else 'shared-trial-result.json'
    timestamp = datetime.datetime.fromtimestamp((state / journal).stat().st_mtime,
                                                datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    suffix = '-staged' if kept else ''
    filename = f'compatibility-check-{kernel}-sn{serial[-4:]}-{timestamp}{suffix}.zip'
    results = results_directory(package)
    results.mkdir(mode=0o700, exist_ok=True)
    results = transaction.state_directory(results)
    archive = results / filename
    content = build_results_archive(state, result, kernel, serial)
    if archive.exists() or archive.is_symlink():
        with os.fdopen(os.open(archive, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
            info = os.fstat(stream.fileno())
            storage.require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                            and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1
                            and info.st_size == len(content) and stream.read(len(content)) == content,
                            'An existing results archive does not match this run')
    else:
        transaction.publish(results, filename, content)
    return archive


def discard_unstarted(state):
    if state.exists() or state.is_symlink():
        state = transaction.state_directory(state)
        if {entry.name for entry in state.iterdir()} <= {'shared-stock.json'}:
            remove_finished_state(state)


def remove_finished_state(state):
    retired = state.with_name('.finished-state')
    allowed = {
        ASSESSMENT, ASSESSMENT_PENDING,
        '.shared-checkpoint.log.tmp', '.shared-trial.log.tmp', 'consent.json', 'issue.zip',
        'pair-context.json', 'pair-restore-intent.json',
        'pair-restore-verified.json', 'pair-stage-intent.json', 'pair-stage-verified.json', 'pair-next-stage-intent.json',
        'pair-write-bootA.json', 'pair-write-bootB.json', 'pair-write-rootfsA.json', 'pair-write-rootfsB.json',
        'shared-boot-intent.json', 'shared-stock.json', 'shared-trial-request.json',
        'shared-trial-result.json', 'shared-trial.log', 'shared-checkpoint.log',
        'shared-device-tree.log', '.shared-device-tree.log.tmp', BOOT_STATE, STAGING_DIAGNOSTICS, RECOVERY_TIMING,
        shared_transaction.STAGED_RESULT, root_slot_evidence.JOURNAL,
    }

    def working_files(directory):
        files = list(directory.iterdir())
        for entry in files:
            info = entry.lstat()
            storage.require(entry.name in allowed and stat.S_ISREG(info.st_mode)
                            and info.st_uid == os.geteuid() and info.st_nlink == 1,
                            'Unexpected working file; results saved and working files retained')
        return files

    if state.exists():
        state = transaction.state_directory(state)
        storage.require(not retired.exists() and not retired.is_symlink(), 'Previous results cleanup is pending')
        storage.require(not (state / 'pair-backup').exists(), 'Recovery backups are still present')
        working_files(state)
        state.rename(retired)
        storage.sync_directory(retired.parent)
    if retired.exists() or retired.is_symlink():
        retired = transaction.state_directory(retired)
        for entry in working_files(retired):
            entry.unlink()
        retired.rmdir()
        storage.sync_directory(retired.parent)


def read_saved_result(archive):
    try:
        with zipfile.ZipFile(archive) as bundle:
            storage.require(bundle.getinfo('result.json').file_size <= 16384, 'Invalid saved result')
            result = json.loads(bundle.read('result.json'))
            if ASSESSMENT in bundle.namelist() and bundle.getinfo(ASSESSMENT).file_size <= 16384:
                result['initial_assessment'] = validated_assessment(json.loads(bundle.read(ASSESSMENT)))
    except (zipfile.BadZipFile, KeyError) as error:
        raise ValueError('Invalid saved compatibility results archive') from error
    return result


def report_saved_trial(package, state, keep_staged, progress, release=None):
    storage.require(not keep_staged, 'No staged compatibility trial was found')
    if ((package / 'bundle_setup.py').is_file()
            and not (package.parent / '.cleanup.json').is_file()):
        raise ValueError('No compatibility check has started in this bundle')
    remove_finished_state(state)
    results = results_directory(package)
    if results.is_dir():
        results = transaction.state_directory(results)
        archives = sorted((path for path in results.glob('compatibility-check-*.zip')
                          if path.is_file() and not path.is_symlink() and not path.name.endswith('-staged.zip')
                          and (release is None or path.name.startswith(
                              'compatibility-check-' + release['kernel']['release'] + '-sn'))),
                          key=lambda path: path.stat().st_mtime_ns)
        if archives:
            progress('Found a saved report. Reading the results archive…')
            archive = archives[-1]
            result = read_saved_result(archive)
            show_report(result, color=sys.stdout.isatty() and 'NO_COLOR' not in os.environ)
            progress(f'Results saved to {archive}')
            return 0 if result['status'] == 'passed' else 1
    raise ValueError('No compatibility check has started')


def recovery_callbacks(package, state, model, boot, config, original, template):
    def reconcile(slot, mode):
        try:
            intent = transaction.load(state, 'shared-boot-intent.json')
        except FileNotFoundError:
            storage.require(verify_environment(), 'Unowned stock boot request')
            return
        storage.require((intent['slot'], intent['mode']) == (slot, mode), 'Boot journal disagrees with trial')
        boot['restore_one_shot'](intent, template, command=stock_boot_command, config=config, runtime=str(state))
        storage.require(verify_environment(), 'Original stock boot settings did not verify')

    def verify_environment():
        values = boot['environment'](command=stock_boot_command, config=config)
        return (boot['RTC_FLAG'].read_text().strip() == '0x0' and
                boot['environment_digest'](values) == original['environment_sha256'])

    def check():
        return guard(package, state, model)

    def check_layout():
        return guard(package, state, model, inventory=False)

    def verify_stock():
        check_layout()
        return verify_environment()
    return reconcile, check, check_layout, verify_stock


def recover_shared_trial(state, boot, config, original, template, callbacks, manual_recovery, keep_staged, progress,
                         package, collect=None):
    reconcile, check, check_layout, verify_stock = callbacks
    # Capture the temporary route before recovery changes the evidence.
    progress('Checking the boot slot and storage layout before collecting diagnostics…')
    check_layout()
    progress('Capturing boot diagnostics before restoration…')
    capture_boot_state(state, boot, config, original, template)
    progress('Reading any startup evidence from the test slot…')
    try:
        root_slot_evidence.collect(state, original['normal_slot'])
    except (OSError, ValueError, KeyError, TypeError):
        progress('Could not read test slot evidence. Continuing with the saved records…')
    announce(KEEP_STAGED_REPORT_STAGES if keep_staged else REPORT_STAGES, 'recover', progress)
    recovery_started = time.monotonic()
    result = shared_transaction.report(state, check, reconcile, verify_stock,
                                       manual_recovery=manual_recovery, keep_staged=keep_staged,
                                       progress=progress, check_layout=check_layout, collect=collect)
    if not keep_staged and not (state / RECOVERY_TIMING).exists():
        transaction.save(state, RECOVERY_TIMING, {'recovery_seconds': round(time.monotonic() - recovery_started, 2)})
    return result


def saved_storage_assessment(assessment, details, partitions):
    """Prefer the original stock scan; fill missing geometry from saved preflight evidence."""
    geometry = baseline.partition_report_fields(partitions)
    status = baseline.PARTITION_REPORT_STATUS
    if assessment:
        if (status not in assessment or
                (assessment[status] == 'unknown' and geometry[status] != 'unknown') or
                (assessment[status] != 'complete' and geometry[status] == 'complete')):
            for key in list(assessment):
                if re.fullmatch(baseline.PARTITION_REPORT_KEY, key):
                    assessment.pop(key)
            assessment.update(geometry)
        for key in ('eMMC sectors', 'eMMC logical block size (bytes)', 'eMMC sector unit'):
            if (assessment.get(key, 'unknown') == 'unknown' and
                    baseline.valid_storage_detail(key, details.get(key))):
                assessment[key] = details[key]
        assessment.setdefault('eMMC sector unit', '512 bytes (Linux sysfs)')
        assessment.setdefault('eMMC logical block size (bytes)', 'unknown')
        assessment.setdefault('eMMC sectors', 'unknown')
        return
    details.update(geometry)
    details.setdefault('eMMC sector unit', '512 bytes (Linux sysfs)')
    details.setdefault('eMMC logical block size (bytes)', 'unknown')
    details.setdefault('eMMC sectors', 'unknown')


def add_saved_hardware(result, original, assessment):
    hw = dict(original.get('hardware', {}))
    details = dict(hw.get('details', {}))
    saved_storage_assessment(assessment, details, original.get('stock', {}).get('partitions'))
    if details:
        hw['details'] = details
    if hw:
        result['stock_hardware'] = hw
    while len(json.dumps(result, indent=2)) > 15800:
        bus = max(('usb', 'i2c', 'sdio'), key=lambda key: len(hw.get(key, [])))
        if hw.get(bus):
            hw[bus] = hw[bus][:-1]
            hw['truncated'] = True
            continue
        # Legacy reports without an initial assessment keep the extra rows here.
        rows = [key for key in details if re.fullmatch(baseline.PARTITION_REPORT_KEY, key)]
        if not rows:
            break
        details.pop(rows[-1])
        details[baseline.PARTITION_REPORT_STATUS] = 'partial (report limit reached)'
    result['initial_assessment'] = assessment


def collect_report_recommendation(result, package, state, original, model, kernel):
    """Record advice with the first restored result so archive retries are immutable."""
    details = dict(result, model=model, kernel=kernel)
    try:
        add_saved_hardware(details, original, read_assessment(state))
        result['report_recommendation'] = report_recommendation.recommendation(
            details, report_recommendation.load_snapshot(package))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        result['report_recommendation'] = {'schema': 1, 'decision': 'request', 'reason': 'incomplete-evidence'}


def report(package, state, manual_recovery=False, keep_staged=False):
    progress = stock_workflow.trial_progress
    progress("Reading the saved compatibility test record…")
    release, model, template = inputs(package)
    if not state.exists() and not state.is_symlink():
        return report_saved_trial(package, state, keep_staged, progress, release)
    boot = runpy.run_path(str(package / 'boot-selection.py'))
    config = package / 'fw_env.config'
    boot['verify_devices'](config)
    original = transaction.load(state, 'shared-stock.json')

    callbacks = recovery_callbacks(package, state, model, boot, config, original, template)
    _, check, check_layout, verify_stock = callbacks

    def collect(result):
        collect_report_recommendation(result, package, state, original, model, release['kernel']['release'])

    result = recover_shared_trial(state, boot, config, original, template, callbacks,
                                  manual_recovery, keep_staged, progress, package, collect=collect)
    announce(REPORT_STAGES, 'archive', progress)
    restored = (state / 'pair-restore-verified.json').is_file()
    add_saved_hardware(result, original, read_assessment(state))
    result['model'] = model
    result['kernel'] = release['kernel']['release']
    archive = save_results(package, state, result, release['kernel']['release'], original['serial_number'])
    if keep_staged:
        show_report(result, color=sys.stdout.isatty() and 'NO_COLOR' not in os.environ)
        progress(f'Results saved to {archive}')
        return 0 if result['status'] == 'passed' else 1
    if (state / 'pair-backup').exists():
        progress('Results archived. Removing the verified recovery backups…')
    # Keep the backups until the ZIP is durably saved.
    shared_transaction.discard_restored_backups(state, check, check_layout=check_layout, verify_stock=verify_stock)
    progress('Removing temporary test files…')
    for name in ('pair-context.json', 'pair-stage-intent.json', 'pair-next-stage-intent.json'):
        transaction.discard_pending(state, name)
    lifecycle = prepare_bundle_cleanup(package, release, archive)
    remove_finished_state(state)
    show_report(result, restored=restored, color=sys.stdout.isatty() and 'NO_COLOR' not in os.environ)
    progress(f'Results saved to {archive}')
    if lifecycle is not None:
        lifecycle['finish_cleanup'](package.parent)
    return 0 if result['status'] == 'passed' else 1


def prepare_bundle_cleanup(package, release, archive):
    if package.name == 'bundle' and (package / 'bundle_setup.py').is_file():
        lifecycle = runpy.run_path(str(package / 'bundle_setup.py'))
        lifecycle['schedule_cleanup'](package, release, archive)
        return lifecycle
