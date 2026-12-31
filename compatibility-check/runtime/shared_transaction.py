# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Coordinate a shared-image trial using the guarded paired storage transaction."""
import os
import re
import stat
import sys
import time

import baseline
import pair_storage as storage
import pair_transaction as transaction
from progress_display import START_STAGES, announce

CHECKPOINTS = {
    'ram-workspace': 'Created the RAM workspace',
    'trial-arguments': 'Verified the one-time boot arguments',
    'kernel-version': 'Verified the K2 Unlocked kernel version',
    'read-only-filesystem': 'Verified the read-only test filesystem',
    'device-tree': 'Verified the selected device tree',
    'display-start': 'Starting display rendering check',
    'splash-done': 'Completed splash rendering attempt',
    'display-state-start': 'Collecting display hardware state',
    'display-done': 'Completed display hardware check',
    'wifi-start': 'Starting Wi-Fi driver check',
    'wifi-done': 'Completed Wi-Fi driver check',
    'input-start': 'Starting touchscreen input discovery',
    'input-done': 'Completed touchscreen input discovery',
    'udisk-start': 'Starting read-only storage check',
    'udisk-done': 'Completed read-only storage check',
    'camera-start': 'Starting camera capability check',
    'camera-capture-start': 'Starting chamber camera capture',
    'camera-done': 'Completed chamber camera check',
    'collection-start': 'Collecting startup logs and device evidence',
    'touch-start': 'Automatic checks saved; physical touch test pending',
    'touch-done': 'Completed or skipped physical touch test',
    'final-saving': 'Saving final compatibility results',
}
STAGED_RESULT = 'shared-staged-result.json'
TRIAL_MODELS = ('k2-plus', 'k2-pro', 'k2')
TRIAL_MODES = tuple('compatibility-' + model for model in TRIAL_MODELS)


def start(state, guard, candidates, model, kernel_release, arm, *, progress=None, timings=None, reuse_staged=False,
          panel=None, selected_guard=None):
    """Back up and verify both writes before allowing the one-time boot request."""
    if model not in TRIAL_MODELS:
        raise ValueError('Unsupported compatibility model')
    route = 'compatibility-' + model
    announce(START_STAGES, 'backup', progress)
    if progress:
        progress('Recording the current slot checksums for backup verification…')
    started = time.monotonic()
    original = guard()
    normal_slot = original['normal_slot']
    if normal_slot not in ('A', 'B'):
        raise ValueError('Unknown normal slot')
    slot = 'B' if normal_slot == 'A' else 'A'
    if set(candidates) != {'boot' + slot, 'rootfs' + slot}:
        raise ValueError('Compatibility payloads must target the inactive pair')

    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-k2unlocked-[0-9]+\.[0-9]+\.[0-9]+', kernel_release):
        raise ValueError('Invalid shared kernel release')
    if reuse_staged:
        if progress:
            progress('Reusing the original test slot backup. Its checksums will be verified before staging.')
    else:
        transaction.prepare(state, guard, initial=original, progress=progress, immediate_stage=True)
    if timings is not None:
        timings['backup_seconds'] = round(time.monotonic() - started, 2)
    announce(START_STAGES, 'stage', progress)
    started = time.monotonic()
    transaction.stage(state, guard, candidates, progress=progress, selected_guard=selected_guard,
                      staged_baseline=original if reuse_staged else None)
    if timings is not None:
        timings['staging_seconds'] = round(time.monotonic() - started, 2)
    if progress:
        guidance = ('Go to the printer now to watch it boot and check the new kernel. '
                    'The printer will restart automatically after the final checks.')
        if sys.stdout.isatty() and 'NO_COLOR' not in os.environ:
            guidance = '\033[1;32m' + guidance + '\033[0m'
        progress('\n\n' + guidance + '\n')
    announce(START_STAGES, 'boot', progress)
    # Staging has already verified the written files and checked the slots.
    # Journal the intended slot before changing the temporary boot route.
    request = {'slot': slot, 'mode': route, 'kernel_release': kernel_release}
    if panel is not None:
        request['panel'] = panel
    transaction.save(state, 'shared-trial-request.json', request)
    arm(slot, route)


def clear_trial_request(state, guard, reconcile, *, progress=None, check_layout=None):
    """Reconcile the owned boot request while preserving the default slot."""
    path = state / 'shared-trial-request.json'
    if path.exists():
        request = transaction.load(state, path.name)
        if (not isinstance(request, dict) or set(request) - {'panel'} != {'slot', 'mode', 'kernel_release'} or
                request['slot'] not in ('A', 'B') or
                request['mode'] not in TRIAL_MODES):
            raise ValueError('Invalid compatibility boot request')
        if progress:
            progress('Checking the boot slot and storage layout before clearing the test request…')
        current = (transaction.guard_recovery_layout(state, check_layout) if check_layout
                   else transaction.guard_context(state, guard))
        if request['slot'] == current['normal_slot']:
            raise ValueError('Compatibility boot request names the normal slot')
        if progress:
            progress('Clearing any remaining temporary boot settings…')
        reconcile(request['slot'], request['mode'])


def restore(state, guard, reconcile, *, progress=None, check_layout=None):
    """Clear the temporary route before restoring verified backups."""
    clear_trial_request(state, guard, reconcile, progress=progress, check_layout=check_layout)
    return transaction.restore(state, guard, progress=progress, check_layout=check_layout)


REQUIRED_CHECKS = {
    'device_tree': ('trial-identity-mismatch', 'device-tree-not-verified'),
    'kernel_version': ('trial-identity-mismatch', 'incomplete-trial-evidence'),
    'test_filesystem': ('trial-identity-mismatch', 'incomplete-trial-evidence'),
    'panel': ('panel-not-verified', 'panel-not-verified'),
    'display_readback': ('display-not-verified', 'display-not-verified'),
    'touchscreen_found': ('touchscreen-not-found', 'touch-not-verified'),
    'touchscreen': ('touch-not-verified', 'touch-not-verified'),
    'udisk': ('udisk-not-verified', 'udisk-not-verified'),
    'chamber_camera': ('chamber-camera-failed', 'chamber-camera-unverified'),
    'wifi_registration': ('wifi-registration-failed', 'wifi-registration-unverified'),
    'startup': ('incomplete-trial-evidence', 'incomplete-trial-evidence'),
    'kernel_log': ('trial-fault-observed', 'incomplete-trial-evidence'),
    'evidence_log': ('unsafe-trial-evidence', 'incomplete-trial-evidence'),
}
VERDICT_POLICY = 'required-checks-v1'


def classify_trial(log, lines, checks, fault):
    """Confirmed failures outrank missing evidence; consent/recovery are separate."""
    if fault:
        return 'failed', 'trial-fault-observed'
    if not log:
        return 'inconclusive', 'missing-trial-evidence'
    if 'trial-arguments=invalid' in lines:
        return 'failed', 'invalid-trial-arguments'
    for key, (failed, _unknown) in REQUIRED_CHECKS.items():
        if checks.get(key) == 'failed':
            return 'failed', failed
    if checks.get('boot') != 'passed':
        return 'inconclusive', 'startup-not-confirmed'
    if 'K2 compatibility check booted' not in lines:
        return 'inconclusive', 'incomplete-trial-evidence'
    for key, (_failed, unknown) in REQUIRED_CHECKS.items():
        outcome = checks.get(key, 'unknown')
        if key == 'wifi_registration' and outcome == 'not-applicable':
            continue
        if outcome != 'passed':
            return 'inconclusive', unknown
    return 'passed', 'shared-kernel-startup-confirmed'


def check_panel(request, lines, result):
    panel = request.get('panel')
    if not isinstance(panel, str) or not panel:
        return 'unknown'
    try:
        model = baseline.panel_model(['lcm_id=' + panel], base=request['mode'] == 'compatibility-k2')
    except ValueError:
        return 'failed'
    if request['mode'] != 'compatibility-' + model:
        return 'failed'
    result['panel'] = panel
    enabled = {match[1] for line in lines
               if (match := re.search(r'\bk2-panel-enabled=([a-z0-9_]+)$', line))}
    return 'passed' if enabled == {panel} else 'failed' if enabled else 'unknown'


def add_trial_details(result, checks, lines):
    touch_counts = [int(match[1]) for line in lines
                    if (match := re.fullmatch(r'physical-touch-targets-result ([0-5])/5', line))]
    if len(touch_counts) == 1:
        result['touch_targets'] = touch_counts[0]
        if (touch_counts[0] == 5 and lines.count('physical-touch-targets-passed') == 1
                and 'touch-target-check-unavailable' not in lines):
            checks['touchscreen'] = 'passed'
    skipped = [line.partition('=')[2] for line in lines if line.startswith('touch-target-skipped=')]
    if len(skipped) == 1 and skipped[0] in ('display-unavailable', 'input-unavailable'):
        result['touch_skip_reason'] = skipped[0]
    readback = [line.partition('=')[2] for line in lines if line.startswith('screen-readback-valid=')]
    if readback in (['0'], ['1']):
        checks['display_readback'] = 'passed' if readback == ['1'] else 'failed'
    checkpoints = [line.partition('=')[2] for line in lines if line.startswith('checkpoint=')]
    last = next((name for name in reversed(checkpoints) if name in CHECKPOINTS), None)
    if last:
        result['last_checkpoint'] = last




def add_beeper_details(result, model, lines):
    """Record native capability and delivered commands; never infer audibility."""
    capabilities = [line.partition('=')[2] for line in lines
                    if line.startswith('physical-beeper-capability=')]
    expected = {'k2-plus': 'pwm-beeper', 'k2-pro': 'gpio-beeper', 'k2': 'gpio-beeper'}.get(model)
    if capabilities == ['unavailable']:
        result['beeper'] = {'capability': 'unavailable', 'audible_confirmation': 'not-tested'}
        return
    if not expected or capabilities != [expected]:
        return
    details = {'capability': expected, 'audible_confirmation': 'not-tested'}
    counts = [(int(match[1]), int(match[2])) for line in lines
              if (match := re.fullmatch(r'physical-beeper-cues-result ([0-5])/([0-5])', line))]
    if (len(counts) == 1 and counts[0][0] <= counts[0][1] == result.get('touch_targets')
            and 'touch-target-check-unavailable' not in lines):
        details['cue_commands'], details['touch_targets'] = counts[0]
    result['beeper'] = details


def device_location(path):
    # Publish physical routing, never arbitrary components of a sysfs path.
    sdio = re.search(r'/(mmc[0-9]{1,2}:[0-9a-fA-F]{4}:[1-7])$', path)
    if sdio:
        return ' at ' + sdio[1]
    usb = re.search(r'/([0-9a-fA-F]{6,8}\.usb)/.*/[0-9]+-([0-9]{1,2}(?:\.[0-9]{1,2}){0,6})(?::[0-9]+\.[0-9]+)?$', path)
    if usb:
        return ' at ' + usb[1] + '/' + usb[2]
    i2c = re.search(r'/([0-9]{1,3}-[0-9a-f]{4})$', path)
    return ' at ' + i2c[1] if i2c else ''


def inventory_snapshot(lines):
    """The early inventory is never substituted for completed binding evidence."""
    try:
        start = lines.index('--- settled devices ---')
    except ValueError:
        return 'initial-only', lines
    if any(line in ('Compatibility noninteractive checks completed.',
                    'Compatibility startup checks completed.') for line in lines[start + 1:]):
        return 'settled', lines[start + 1:]
    return 'initial-only', lines[:start]


def observed_devices(lines):
    records = {}
    for line in lines:
        match = re.match(r'device=(\S+) driver=([A-Za-z0-9_.-]{1,40}) modalias='
                         r'(sdio:c[0-9a-fA-F]{2}v[0-9a-fA-F]{4}d[0-9a-fA-F]{4}|'
                         r'i2c:[a-zA-Z0-9_.-]{1,48}|usb:v[0-9A-F]{4}p[0-9A-F]{4})', line)
        if match:
            records[match[1]] = (match[3], match[2])
        else:
            goodix = re.fullmatch(r'device=(\S+) driver=(Goodix-TS|unbound) modalias=of:NtouchscreenTnullCgoodixgt911\s*', line)
            if goodix:
                records[goodix[1]] = ('i2c:goodix-gt911', goodix[2])
    return records


def trial_devices(lines):
    _, snapshot = inventory_snapshot(lines)
    records = observed_devices(snapshot)
    # Collapse like-driver USB interfaces only; distinguish genuine different
    # interface bindings on the same physical device rather than conflating them.
    groups = {}
    for path, (alias, driver) in records.items():
        groups.setdefault((alias, device_location(path)), set()).add(driver)
    output = set()
    for path, (alias, driver) in records.items():
        location = device_location(path)
        if alias.startswith('usb:') and len(groups[alias, location]) > 1:
            interface = re.search(r':([0-9]{1,2}\.[0-9]{1,2})$', path)
            if interface:
                location += ' interface ' + interface[1]
        output.add(alias + ' driver=' + driver + location)
    return sorted(output)[:48]


SDIO_RADIOS = {
    'sdio:c00v02D0dA9BF': ('ap6256', 'brcmfmac', 'brcmfmac', ('sdio:c02v02D0dA9BF', 'sdio:c00v02D0dA9BF')),
    'sdio:c00v02D0dA9A6': ('ap6212a', 'brcmfmac', 'brcmfmac', ('sdio:c02v02D0dA9A6', 'sdio:c00v02D0dA9A6')),
    'sdio:c07vC8A1dC08D': ('aic8800dc', 'aicwf_sdio', 'aicbsp_sdio', ('sdio:c07vC8A1dC18D', 'sdio:c07vC8A1dC08D')),
    'sdio:c07vC8A1d0082': ('aic8800d80', 'aicwf_sdio', 'aicbsp_sdio', ('sdio:c07vC8A1d0182', 'sdio:c07vC8A1d0082')),
}


def sdio_role(address, alias, primary):
    if primary is None:
        return 'unclassified', None
    radio, first, second, aliases = primary
    function = address.rsplit(':', 1)[1]
    if function == '1' and alias in SDIO_RADIOS:
        return 'required Wi-Fi primary', first
    if function == '2' and alias in aliases:
        return 'required Wi-Fi secondary', second
    if (function == '3' and radio.startswith('ap') and alias.startswith('sdio:c02')
            and alias in aliases):
        return 'Bluetooth, not required for Wi-Fi', None
    return 'not evaluated by Wi-Fi check', None


def trial_sdio(lines):
    _, snapshot = inventory_snapshot(lines)
    devices = {}
    for path, (alias, driver) in observed_devices(snapshot).items():
        address = device_location(path).removeprefix(' at ')
        if alias.startswith('sdio:') and re.fullmatch(r'mmc[0-9]{1,2}:[0-9a-fA-F]{4}:[1-7]', address):
            devices[address] = (alias, driver)
    result = []
    for address, (alias, driver) in sorted(devices.items())[:16]:
        primary_address = address.rsplit(':', 1)[0] + ':1'
        detected = devices.get(primary_address, ('', ''))[0]
        role, expected = sdio_role(address, alias, SDIO_RADIOS.get(detected))
        result.append({'address': address, 'alias': alias, 'driver': driver,
                       'role': role, 'expected_driver': expected})
    return result


def usb_irq_records(lines):
    host = r'([0-9a-f]{6,8}\.usb)'
    configs = {}
    selections = {}
    samples = {}
    for line in lines:
        match = re.fullmatch(r'usb-irq-config host=' + host +
                             r' marker=(present|absent) dt=([0-6]|absent|invalid) bus=([0-9]{1,3}|unknown|ambiguous)', line)
        if match:
            configs.setdefault(match[1], []).append(match.groups()[1:])
        match = re.fullmatch(r'(?:\[\s*[0-9]+\.[0-9]+\]\s*)?ehci-platform ' + host +
                             r': IRQ threshold ([0-9]{1,2}) microframes \(([0-9]{1,5}) us\)', line)
        if match:
            frames, microseconds = int(match[2]), int(match[3])
            if frames in (1, 2, 4, 8, 16, 32, 64) and microseconds == frames * 125:
                # The same boot message may appear in the early and final logs.
                selections.setdefault(match[1], set()).add(microseconds)
        match = re.fullmatch(r'usb-irq-sample stage=(begin|end) host=' + host +
                             r' bus=([0-9]{1,3}) irq=([0-9]{1,6}) uptime=([0-9]{1,9})\.([0-9]{2}) total=([0-9]{1,16})', line)
        if match:
            stage, address, bus, irq, seconds, centis, total = match.groups()
            samples.setdefault((address, stage), []).append((int(bus), int(irq),
                                                            int(seconds) * 100 + int(centis), int(total)))
    return configs, selections, samples


def usb_irq_evidence(lines, devices):
    """Parse optional, bounded EHCI evidence. It never changes the trial verdict."""
    configs, selections, samples = usb_irq_records(lines)
    fallbacks = [line.partition('=')[2] for line in lines if line.startswith('usb-irq-fallback=')]
    fallback = int(fallbacks[0]) if len(fallbacks) == 1 and fallbacks[0] in tuple('0123456') else None
    rows = []
    for address in sorted(set(configs) | set(selections))[:16]:
        config = configs.get(address, [])
        marker, exponent, bus = config[0] if len(config) == 1 else ('unknown', 'unknown', 'unknown')
        bus_number = int(bus) if bus.isdigit() else None
        row = {'controller': address, 'camera_marker': marker,
               'dt_threshold_exponent': int(exponent) if exponent.isdigit() else None,
               'dt_threshold_state': 'configured' if exponent.isdigit() else exponent,
               'root_hub_bus': bus_number, 'boot_selected_us': None, 'effective_us': None,
               'devices': [device for device in devices if f' at {address}/' in device]}
        selected = selections.get(address, set())
        if len(selected) == 1:
            row['boot_selected_us'] = next(iter(selected))
        begin = samples.get((address, 'begin'), [])
        end = samples.get((address, 'end'), [])
        if len(begin) == len(end) == 1:
            first, last = begin[0], end[0]
            if first[:2] == last[:2] and first[0] == bus_number and last[2] > first[2] and last[3] >= first[3]:
                elapsed = last[2] - first[2]
                delta = last[3] - first[3]
                row['camera_interval'] = {'irq': first[1], 'elapsed_ms': elapsed * 10,
                                          'interrupts': delta, 'interrupts_per_second': round(delta * 100 / elapsed, 2)}
        rows.append(row)
    return {'capture_observed': 'usb-irq-evidence=observed' in lines,
            'global_fallback_exponent': fallback, 'controllers': rows}


def chamber_capture(model, lines, result):
    resolution = '720p' if model in ('k2-pro', 'k2') else '1080p'
    markers = [line for line in lines if line in ('uvc-1080p-repeated-capture-passed',
                                                   'uvc-720p-repeated-capture-passed')]
    devices = [line for line in lines if line.startswith('chamber-usb=')]
    samples = [line for line in lines if line.startswith('uvc-capture-summary ')]
    if len(devices) != 1 or not re.fullmatch(
            r'chamber-usb=[0-9a-fA-F]{4}:[0-9a-fA-F]{4} rev=[0-9a-fA-F]{4} mode=h264-' + resolution + '15',
            devices[0]):
        return 'unknown'
    result['chamber_device'] = devices[0]
    if len(samples) != 1:
        if len(samples) == 0 and 'uvc-1080p-negotiation-failed' in lines:
            return 'failed'
        return 'unknown'
    sample = re.fullmatch(r'uvc-capture-summary ([0-9]{1,3}) frames ([0-9]{1,6}) errors ([0-9]{1,6}) ms', samples[0])
    if not sample:
        return 'unknown'
    result['chamber_capture'] = samples[0]
    if sample.group(1, 2) != ('30', '0'):
        return 'failed'
    if ('chamber-check-unavailable' in lines or markers != [f'uvc-{resolution}-repeated-capture-passed']):
        return 'unknown'
    return 'passed'


WIFI_OUTCOMES = {
    'registered-down': 'passed',
    'secondary-missing': 'failed',
    'module-load-failed': 'failed',
    'bind-or-registration-failed': 'failed',
    'interface-unexpected-up': 'failed',
    'probe-error': 'unknown',
    'probe-timeout': 'unknown',
    'firmware-unavailable': 'unknown',
    'no-radio': 'unknown',
    'unsupported': 'unknown',
    'ambiguous': 'unknown',
}


def wifi_registration(lines, result):
    statuses = [line.partition('=')[2] for line in lines if line.startswith('wifi-check=')]
    if len(statuses) != 1 or statuses[0] not in WIFI_OUTCOMES:
        return 'unknown'
    result['wifi_status'] = statuses[0]
    radios = [line.partition('=')[2] for line in lines if line.startswith('wifi-radio=')]
    if len(radios) == 1 and radios[0] in ('ap6256', 'ap6212a', 'aic8800dc', 'aic8800d80'):
        result['wifi_radio'] = radios[0]
    if statuses[0] == 'registered-down' and 'wifi_radio' not in result:
        result['wifi_status'] = 'probe-evidence-incomplete'
        return 'unknown'
    return WIFI_OUTCOMES[statuses[0]]


def compare_stock_wifi(result, hardware):
    """A missing trial radio is not evidence of an absent stock radio."""
    if not isinstance(hardware, dict):
        return
    observed = hardware.get('sdio')
    if not isinstance(observed, list):
        return
    radios = {SDIO_RADIOS[item['modalias']][0] for item in observed
              if isinstance(item, dict) and isinstance(item.get('modalias'), str)
              and item['modalias'] in SDIO_RADIOS}
    if len(radios) == 1:
        expected = next(iter(radios))
        if result.get('wifi_status') == 'no-radio':
            result['wifi_expected_stock_radio'] = expected
            result['wifi_status'] = 'enumeration-failed'
            result['checks']['wifi_registration'] = 'failed'
        elif result.get('wifi_status') == 'registered-down' and result.get('wifi_radio') != expected:
            result['wifi_expected_stock_radio'] = expected
            result['wifi_status'] = 'radio-identity-mismatch'
            result['checks']['wifi_registration'] = 'failed'
    elif (result.get('wifi_status') == 'no-radio' and not observed and hardware.get('sdio_inventory_complete') is True
          and hardware.get('stock_wlan0') == 'absent' and not hardware.get('truncated')):
        result['wifi_status'] = 'not-applicable-no-radio'
        result['checks']['wifi_registration'] = 'not-applicable'


def add_inventory(result, lines):
    devices = trial_devices(lines)
    if devices:
        result['trial_devices'] = devices
        result['trial_inventory_stage'] = inventory_snapshot(lines)[0]
        sdio = trial_sdio(lines)
        if sdio:
            result['trial_sdio'] = sdio


def udisk_result(lines):
    udisk = [line.partition('=')[2] for line in lines if line.startswith('udisk=')]
    udisk_statuses = {
        'mounted-read-only': 'passed',
        'mounted-read-only-journal-recovery-required': 'passed',
        'read-only-mount-failed': 'failed',
    }
    status = udisk_statuses.get(udisk[0], 'unknown') if len(udisk) == 1 else 'unknown'
    if status == 'failed' and any(line in lines for line in (
            'udisk-probe-reason=timeout', 'udisk-probe-reason=unknown',
            'udisk-probe-reason=device-unverified', 'udisk-probe-reason=partition-missing-or-ambiguous')):
        return 'unknown'
    return status


def assess(request, log, *, stock_restored, stock_hardware=None):
    """Classify bounded trial output after stock restoration has been verified."""
    if stock_restored is not True:
        raise ValueError('Stock restoration must verify before reporting a trial result')
    if request['slot'] not in ('A', 'B') or request['mode'] not in TRIAL_MODES:
        raise ValueError('Invalid shared trial request')
    if not isinstance(log, bytes) or len(log) > 132 * 1024:
        raise ValueError('Shared trial log exceeds its bound')
    lines = log.decode('utf-8', errors='replace').splitlines()
    expected = {'model': request['mode'].removeprefix('compatibility-'),
                'kernel': request['kernel_release'],
                'root': '/dev/mmcblk0p' + {'A': '6', 'B': '7'}[request['slot']]}
    fields = {'model': 'device_tree', 'kernel': 'kernel_version', 'root': 'test_filesystem'}
    checks = {}
    for field, value in expected.items():
        observed = [line.partition('=')[2] for line in lines if line.startswith(field + '=')]
        checks[fields[field]] = 'passed' if observed == [value] else 'failed' if observed else 'unknown'
    tree_mismatch = 'The selected device tree disagrees with the stock model.' in lines
    fault = any(marker in line for line in lines for marker in ('Kernel panic', 'Oops:', 'BUG:', 'WARNING: CPU:'))
    complete = ('Compatibility startup checks completed.' in lines or
                'Compatibility noninteractive checks completed.' in lines)
    checks['boot'] = ('passed' if 'K2 compatibility check booted' in lines or 'checkpoint=ram-workspace' in lines
                      else 'unknown')
    checks['startup'] = 'passed' if complete else 'unknown'
    checks['kernel_log'] = 'failed' if fault else 'passed' if complete and '--- kernel log ---' in lines else 'unknown'
    checks['evidence_log'] = 'passed' if log else 'unknown'
    touchscreen = [line for line in lines if line.startswith('touchscreen=')]
    checks['touchscreen_found'] = ('passed' if touchscreen == ['touchscreen=found']
                                   else 'failed' if touchscreen == ['touchscreen=missing']
                                   else 'unknown')
    checks['udisk'] = udisk_result(lines)
    if tree_mismatch:
        checks['device_tree'] = 'failed'
    result = {'checks': checks, 'verdict_policy': VERDICT_POLICY}
    add_inventory(result, lines)
    result['usb_irq'] = usb_irq_evidence(lines, result.get('trial_devices', []))
    checks['wifi_registration'] = wifi_registration(lines, result)
    checks['chamber_camera'] = chamber_capture(expected['model'], lines, result)
    checks['panel'] = check_panel(request, lines, result)
    add_trial_details(result, checks, lines)
    add_beeper_details(result, expected['model'], lines)
    compare_stock_wifi(result, stock_hardware)
    result['status'], result['reason'] = classify_trial(log, lines, checks, fault)
    return result


def read_evidence(state, *, early=False, device_tree=False):
    """Read the bounded private log written by the trial rootfs."""
    state = transaction.state_directory(state)
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        name = 'shared-device-tree.log' if device_tree else 'shared-checkpoint.log' if early else 'shared-trial.log'
        descriptor = os.open(state / name, flags)
    except FileNotFoundError:
        return b''
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
                info.st_nlink != 1 or info.st_mode & 0o077 or info.st_size > 132 * 1024):
            raise ValueError('Unsafe shared trial log')
        log = stream.read(132 * 1024 + 1)
        if len(log) != info.st_size:
            raise ValueError('Shared trial log changed during retrieval')
        return log


def checkpoint_order(log):
    # New snapshots alternate the two existing evidence records. The
    # sequence marker is part of their CRC-protected payload.
    records = re.findall(rb'^checkpoint-sequence=([0-9]{1,4})$', log, re.M)
    return int(records[-1]) if records else 0


def newest_evidence(state):
    final = read_evidence(state)
    if final:
        return final
    first = read_evidence(state, early=True)
    second = read_evidence(state, device_tree=True)
    # A legacy bundle does not include a sequence. It wrote the device-tree
    # record second, so retain its established fallback preference.
    return first if checkpoint_order(first) > checkpoint_order(second) else second or first


def read_trial_result(state, progress):
    if progress:
        progress("Reading the test startup log…")
    try:
        request = transaction.load(state, 'shared-trial-request.json')
    except FileNotFoundError:
        result = {'status': 'inconclusive', 'reason': 'trial-not-requested', 'verdict_policy': VERDICT_POLICY}
    else:
        try:
            log = newest_evidence(state)
        except (OSError, ValueError):
            result = {'status': 'inconclusive', 'reason': 'unsafe-trial-evidence', 'verdict_policy': VERDICT_POLICY}
        else:
            try:
                original = transaction.load(state, 'shared-stock.json')
            except (OSError, ValueError):
                original = {}
            hardware = original.get('hardware') if isinstance(original, dict) else None
            result = assess(request, log, stock_restored=True, stock_hardware=hardware)
    return result


def report(state, guard, reconcile, verify_stock, *, manual_recovery=False, keep_staged=False,
           progress=None, check_layout=None, collect=None):
    """Restore owned state and publish the result while the command holds its lock."""
    state = transaction.state_directory(state)
    name = STAGED_RESULT if keep_staged else 'shared-trial-result.json'
    try:
        saved = transaction.load(state, name)
    except FileNotFoundError:
        saved = None
    if keep_staged:
        if (not (state / 'pair-stage-verified.json').is_file() or
                not (state / 'shared-trial-request.json').is_file() or
                (state / 'pair-restore-intent.json').exists()):
            raise ValueError('Keeping the test slot requires completed staging and no restoration in progress')
        clear_trial_request(state, guard, reconcile, progress=progress, check_layout=check_layout)
    elif (state / 'pair-stage-intent.json').exists() or (state / 'pair-stage-intent.json').is_symlink():
        if saved is None:
            restore(state, guard, reconcile, progress=progress, check_layout=check_layout)
        else:
            if progress:
                progress("Rechecking the previously restored slot against the saved hashes…")
            transaction.guard_context(state, guard, all_payloads=True)
    else:
        require_unstaged(state)
    if progress:
        progress('Verifying the original default and cleared temporary boot settings…' if keep_staged else
                 'Verifying recovery before preparing the report…')
    if verify_stock() is not True:
        raise ValueError('Stock verification failed; recovery state has been retained')
    stock_checks = {
        'stock_preflight': 'passed' if (state / 'consent.json').is_file() else 'unknown',
        'staged': 'passed' if (state / 'pair-stage-verified.json').is_file() else 'unknown',
        'default_slot': 'passed',
        'inactive_slot': 'passed' if (state / 'pair-restore-verified.json').is_file() else 'unknown',
    }
    if saved is not None:
        return dict(saved, checks={**saved.get('checks', {}), **stock_checks})

    result = read_trial_result(state, progress)
    result.setdefault('checks', {}).update(stock_checks)
    result.update(stock_restored=not keep_staged, manual_recovery=bool(manual_recovery))
    if keep_staged:
        result.update(test_slot_kept=True, temporary_handler_cleared=True)
    if collect and stock_checks['inactive_slot'] == 'passed':
        collect(result)
    transaction.save(state, name, result)
    return result


def require_unstaged(state):
    """A missing stage intent is safe only when no later write/boot markers exist."""
    later = {'pair-stage-verified.json', 'pair-next-stage-intent.json', 'pair-restore-intent.json',
             'pair-restore-verified.json', 'shared-trial-request.json', 'shared-boot-intent.json',
             STAGED_RESULT, 'root-slot-evidence.json'}
    for path in state.iterdir():
        name = path.name
        if name.startswith('.kernel-test-') and name.endswith('.pending'):
            name = name[len('.kernel-test-'):-len('.pending')]
        if name in later or name.startswith('pair-write-'):
            raise ValueError('A later trial journal exists without its stage intent; retain backups')


def remove_owned_backups(state, normal):
    backup = transaction.state_directory(state / 'pair-backup')
    allowed = {name + '.backup': storage.PAYLOADS[name][1] for name in storage.pair(normal)}
    allowed['verified.json'] = 4096
    files = list(backup.iterdir())
    for path in files:
        info = path.lstat()
        if (path.name not in allowed or not stat.S_ISREG(info.st_mode) or
                info.st_uid != os.geteuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or
                info.st_size > allowed[path.name]):
            raise ValueError('Unknown or unsafe shared trial backup file')
    for path in files:
        path.unlink()
    storage.sync_directory(backup)
    backup.rmdir()
    storage.sync_directory(state)


def discard_restored_backups(state, guard, *, check_layout=None, verify_stock=None):
    """Remove only owned backup files after a durable report and verified stock state."""
    state = transaction.state_directory(state)
    backup = state / 'pair-backup'
    intent = state / 'pair-stage-intent.json'
    staged = intent.exists() or intent.is_symlink()
    if not staged and not backup.exists() and not backup.is_symlink():
        return
    result = transaction.load(state, 'shared-trial-result.json')
    if result.get('stock_restored') is not True:
        raise ValueError('Verified restoration and report required before deleting backups')
    if staged:
        if not (state / 'pair-restore-verified.json').is_file():
            raise ValueError('Verified restoration and report required before deleting backups')
        context = (transaction.guard_recovery_layout(state, check_layout) if check_layout
                   else transaction.guard_context(state, guard, all_payloads=True))
    else:
        # Backups are copied before the durable stage intent and no device is
        # written until after it. A partial copy can therefore be removed after
        # proving that the original stock topology and boot environment agree.
        require_unstaged(state)
        context = transaction.checked_sample(guard())
        if verify_stock is None or verify_stock() is not True:
            raise ValueError('Original stock boot settings did not verify; retain backups')
        saved = state / 'pair-context.json'
        if saved.exists() or saved.is_symlink():
            transaction.guard_context(state, guard, all_payloads=True)
    if backup.exists() or backup.is_symlink():
        remove_owned_backups(state, context['normal_slot'])
