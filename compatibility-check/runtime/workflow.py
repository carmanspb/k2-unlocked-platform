"""Guarded K2 Plus development trial. Releases must independently qualify this backend."""
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import urllib.request
import zipfile

import baseline

SIZE = 16 * 1024 * 1024
OFFSET = 14 * 1024 * 1024
PAGE = 4096
A = '/dev/mmcblk0p4'
B = '/dev/mmcblk0p5'
FLAG = Path('/sys/class/rtc/rtc0/device/flag')
UPDATES = {'k2_diag_load': 'sunxi_flash read 43000000 bootB',
           'k2_diag_boot': 'setenv bootargs ${bootargs} k2_diagnostic_trial=1; bootm 43000000',
           'boot_fastboot': 'run k2_diag_load k2_diag_boot'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    require(not path.is_symlink(), 'Unsafe state file')
    return json.loads(path.read_text())


def environment():
    text = subprocess.check_output(['fw_printenv'], timeout=10, stderr=subprocess.DEVNULL).decode()
    rows = text.splitlines()
    require(all('=' in row for row in rows), 'Unrecognized boot environment')
    values = dict(row.split('=', 1) for row in rows)
    require(len(values) == len(rows), 'Duplicate boot environment keys')
    return values


def set_environment(values):
    for key, value in values.items():
        require(key in UPDATES, 'Attempt to change a normal boot selector')
        subprocess.run(['fw_setenv', key] + ([] if value is None else [value]),
                       check=True, timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def idle(package=None):
    port = read_json(package / 'qualification.json').get('moonraker_port', 7125) if package is not None else 7125
    require(type(port) is int and port in (7125, 7126), 'Unqualified local Moonraker status port')
    endpoint = (f'http://127.0.0.1:{port}/printer/objects/query?webhooks=state&print_stats=state&idle_timeout=state'
                '&motion_report=live_velocity,live_extruder_velocity&extruder=target&heater_bed=target'
                '&heater_generic%20chamber_heater=target')
    with urllib.request.urlopen(endpoint, timeout=5) as response:
        value = json.loads(response.read(128 * 1024))['result']['status']
    require(value['webhooks']['state'] == 'ready', 'Printer is not ready')
    require(value['print_stats']['state'] not in ('printing', 'paused'), 'Printer is printing or paused')
    require(value['idle_timeout']['state'] != 'Printing', 'Printer is busy')
    motion = value['motion_report']
    require(all(type(motion.get(name)) in (int, float) and abs(motion[name]) < 0.001
                for name in ('live_velocity', 'live_extruder_velocity')),
            'Printer is moving or motion telemetry is unavailable')
    require(all(value[name]['target'] == 0 for name in
                ('extruder', 'heater_bed', 'heater_generic chamber_heater')), 'A heater target is nonzero')


def block_size(descriptor):
    # Linux encodes sizeof(size_t), rather than the 64-bit result size, in this ioctl.
    # Stock ARM32 therefore needs 0x80041272; AArch64/x86-64 use 0x80081272.
    request = 0x80001272 | (struct.calcsize('P') << 16)
    return struct.unpack('Q', fcntl.ioctl(descriptor, request, bytes(8)))[0]


def read_block(path, size, minor):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(descriptor)
        require(stat.S_ISBLK(info.st_mode) and info.st_rdev == os.makedev(179, minor), 'Unexpected block device')
        actual = block_size(descriptor)
        require(actual == size, 'Unexpected partition size')
        result = bytearray()
        while len(result) < size:
            chunk = os.read(descriptor, min(128 * 1024, size - len(result)))
            require(bool(chunk), 'Truncated partition read')
            result.extend(chunk)
        return bytes(result)
    finally:
        os.close(descriptor)


def write_b(data):
    require(len(data) == SIZE, 'Inactive kernel size mismatch')
    # Open the fixed inactive block node directly; never follow /dev/by-name aliases.
    descriptor = os.open(B, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_DSYNC)
    try:
        info = os.fstat(descriptor)
        require(stat.S_ISBLK(info.st_mode) and info.st_rdev == os.makedev(179, 5), 'Inactive kernel device mismatch')
        require(block_size(descriptor) == SIZE,
                'Inactive kernel geometry mismatch')
        cursor = 0
        while cursor < len(data):
            count = os.pwrite(descriptor, data[cursor:cursor + 128 * 1024], cursor)
            require(count > 0, 'Short inactive kernel write')
            cursor += count
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    require(read_block(B, SIZE, 5) == data, 'Inactive kernel readback failed')


def save_bytes(path, data):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def stage_marker(state, name):
    save_bytes(state / name, b'1\n')
    descriptor = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def slot_tools(package):
    spec = importlib.util.spec_from_file_location('kernel_test_slot_log', package / 'slot_log.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_stock_panel(profile, read=None):
    require(profile == 'stock-1.1.8.0-gc9503-rgb', 'Unknown peripheral panel profile')
    read = read or (lambda path: Path(path).read_bytes())
    node = '/proc/device-tree/soc@3000000/lcd0@5461000/'
    require(read(node + 'lcd_driver_name').rstrip(b'\0') == b'gc9503cv_ue_480_800',
            'Running stock selected a different display panel')
    values = {'lcd_used': 1, 'lcd_x': 480, 'lcd_y': 800, 'lcd_dclk_freq': 25,
              'lcd_hbp': 20, 'lcd_ht': 510, 'lcd_hspw': 10,
              'lcd_vbp': 24, 'lcd_vt': 844, 'lcd_vspw': 4,
              'lcd_hv_clk_phase': 2, 'lcd_hv_sync_polarity': 0}
    for name, expected in values.items():
        require(read(node + name) == struct.pack('>I', expected), 'Stock display timing mismatch: ' + name)
    for index, cells in enumerate(((4,13,0), (1,11,0), (1,10,0), (1,12,1), (1,9,0))):
        value = read(node + 'lcd_gpio_' + str(index))
        require(len(value) == 16 and value[4:] == struct.pack('>3I', *cells),
                'Stock display wiring mismatch: lcd_gpio_' + str(index))


def qualified_stock(package, current, allow_inactive_changes=False, *, request_flag='0x0'):
    qualification = read_json(package / 'qualification.json')
    require(qualification.get('schema') == 1 and qualification.get('normal_slot') == 'A',
            'Only the qualified A-default K2 Plus development configuration is supported')
    require(not current['errors'], 'Stock inventory is incomplete')
    expected = qualification['stock']
    for name in ('model', 'compatible', 'kernel', 'root', 'serial_number', 'boot_settings', 'partitions'):
        require(current[name] == expected[name], 'Stock qualification mismatch: ' + name)
    require(current['kernel_sha256'].get('bootA') == expected['kernel_sha256']['bootA'], 'Original kernel A differs from qualification')
    if not allow_inactive_changes:
        require(current['kernel_sha256'] == expected['kernel_sha256'], 'Stock qualification mismatch: kernel_sha256')
    require(current['boot_settings'] == {'bootcmd': 'run setargs_nand boot_normal',
            'boot_normal': 'sunxi_flash read 43000000 ${boot_partition};bootm 43000000',
            'boot_partition': 'bootA', 'root_partition': 'rootfsA', 'boot_fastboot': 'fastboot'},
            'Normal boot configuration is not the qualified stock configuration')
    require(current['boot_settings']['boot_partition'] == 'bootA' and
            current['boot_settings']['root_partition'] == 'rootfsA' and current['root'] == '/dev/mmcblk0p6',
            'The active/default slot is not the qualified original A')
    require(FLAG.read_text().strip() == request_flag, 'Unexpected stock one-shot request state')
    require(current['network'].get('wlan0', {}).get('address') == qualification['stock_mac'],
            'Wireless identity does not match the private development bundle')
    # Hash the stock flattened tree, not arbitrary sysfs hardware-control attributes.
    stock_tree = Path('/sys/firmware/fdt').read_bytes()
    if 'stock_tree_fingerprint' in qualification:
        require(baseline.tree_fingerprint(stock_tree) == qualification['stock_tree_fingerprint'],
                'Parsed stock hardware tree differs from the qualified board')
    else:
        require(hashlib.sha256(stock_tree).hexdigest() == qualification['stock_fdt_sha256'],
                'Stock hardware tree differs from the qualified board')
    if qualification.get('peripheral_profile') is not None:
        check_stock_panel(qualification['peripheral_profile'])
    idle(package)
    return qualification


def preflight(package, state):
    current = baseline.capture(include_regulatory=True)
    baseline.save(state / 'baseline.json', current)
    try:
        qualification = qualified_stock(package, current)
        tools = slot_tools(package)
        image = (package / 'boot.img').read_bytes()
        tools.validate_guard(image)
        require(image[OFFSET:OFFSET + 16] == b'K2SLOTLOGv2'.ljust(16, b'\0') and
                not any(image[OFFSET + PAGE:]), 'Expected an unused two-phase log image')
        require(b'k2_kernel_test=1' in image[:2048], 'Kernel-test boot flag missing')
        require(os.statvfs(state).f_bavail * os.statvfs(state).f_frsize > 96 * 1024 * 1024,
                'Insufficient free space for private backups and issue report')
        return dict(safe_to_trial=True, model=current['model'], serial_number=current['serial_number'],
                    mac_address=qualification['stock_mac'], kernel_build=qualification['kernel_build'])
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        baseline.save(state / 'blocked.json', {'reason': str(error)})
        return {'safe_to_trial': False}


def original_stock(state, package=None):
    original = read_json(state / 'baseline.json')
    current = baseline.capture()
    require(current['serial_number'] == original['serial_number'] and current['root'] == original['root'] and
            current['kernel'] == original['kernel'], 'Reconnect to this run\'s original stock firmware first')
    require(current['kernel_sha256'].get('bootA') == original['kernel_sha256']['bootA'], 'Original kernel A changed')
    request = FLAG.read_text().strip()
    owned_unconsumed = (request == '0x5f' and current['boot_id'] == original['boot_id'] and
                        (state / 'trial-requested').is_file())
    require(request == '0x0' or owned_unconsumed, 'One-shot request has not cleared')
    idle(package)
    return original, current


def trial_progress(message):
    # A closed terminal must not interrupt an active recovery operation.
    try:
        print(message, flush=True)
    except OSError:
        pass


def print_trial_result(status, restoration_verified):
    if restoration_verified:
        trial_progress('Restoration verified. The original firmware is running.')
    trial_progress('Kernel compatibility result: ' + status.upper())
    if status in ('failed', 'inconclusive'):
        trial_progress('Help improve K2 Unlocked by attaching issue.zip to a kernel compatibility report.')
        trial_progress('Review the archive before sharing. It includes the printer serial number and MAC address.')
        trial_progress('https://github.com/carmanspb/k2-unlocked/issues/new?template=bug_report.yml&title=Kernel%20compatibility%20test')


def start(package, state, receipt):
    current = baseline.capture()
    qualified_stock(package, current)
    require(baseline.compare(read_json(state / 'baseline.json'), current)['status'] == 'passed',
            'Stock state changed after preflight')
    require(receipt['serial_number'] == current['serial_number'] and receipt['accepted'] is True,
            'Consent does not match this printer')
    original_env = environment()
    require(not any(name in original_env for name in ('k2_diag_load', 'k2_diag_boot')), 'Existing trial boot handlers')
    baseline.save(state / 'environment.json', original_env)
    trial_progress('Backup: saving and verifying the inactive kernel before writing.')
    old_b = read_block(B, SIZE, 5)
    require(hashlib.sha256(old_b).hexdigest() == current['kernel_sha256']['bootB'], 'Inactive kernel changed')
    save_bytes(state / 'bootB.backup', old_b)
    for name, minor in (('env', 2), ('env-redund', 3)):
        save_bytes(state / (name + '.backup'), read_block('/dev/mmcblk0p' + str(minor), 1024 * 1024, minor))
    require((state / 'bootB.backup').read_bytes() == old_b and environment() == original_env, 'Backup verification failed')
    stage_marker(state, 'backup-verified')
    # Journal intent before the first write, so --report can recover a partial stage.
    trial_progress('Staging: writing and verifying the inactive kernel.')
    stage_marker(state, 'staging-started')
    write_b((package / 'boot.img').read_bytes())
    require(environment() == original_env, 'Boot environment changed during staging')
    set_environment(UPDATES)
    require(environment() == dict(original_env, **UPDATES), 'One-shot handler readback failed')
    require(baseline.Stock().sha256(A) == current['kernel_sha256']['bootA'], 'Original kernel A changed')
    idle(package)
    stage_marker(state, 'trial-requested')
    FLAG.write_text('bootloader\n')
    require(FLAG.read_text().strip() == '0x5f', 'One-shot request readback failed')
    os.sync()
    print('One-time kernel check requested. Reconnect after return and run --report.', flush=True)
    subprocess.Popen(['/sbin/reboot'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return 0


def report(package, state, manual_recovery=False):
    require(state.is_dir() and not state.is_symlink(), 'No safe run state exists')
    if manual_recovery and not (state / 'manual-recovery.json').exists():
        baseline.save(state / 'manual-recovery.json', {'power_cycle_required': True, 'source': 'operator report'})
    manual_recovery = (state / 'manual-recovery.json').exists()
    original = read_json(state / 'baseline.json')
    current = original
    if (state / 'staging-started').exists():
        original, current = original_stock(state, package)
    result = {'schema': 1, 'status': 'inconclusive', 'serial_number': original['serial_number'],
              'network': {name: {'address': value.get('address')} for name, value in original['network'].items()},
              'privacy': original['privacy'], 'checks': {}, 'scope': 'Kernel compatibility checks and recovery; no printing or actuator qualification.'}
    consent = state / 'consent.json'
    if consent.exists():
        result['acknowledgment'] = read_json(consent)
    if (state / 'restoration-verified').exists():
        require(current['kernel_sha256'] == original['kernel_sha256'], 'Stock kernels differ from the restored run')
        result = read_json(package / 'report.json')
        return finish_report(package, state, result, manual_recovery)
    if (state / 'staging-started').exists():
        require((state / 'backup-verified').is_file(), 'Staging lacks verified recovery backup')
        backup = (state / 'bootB.backup').read_bytes()
        require(hashlib.sha256(backup).hexdigest() == original['kernel_sha256']['bootB'], 'Private recovery backup is corrupt')
        env = read_json(state / 'environment.json')
        observed = environment()
        require(all(value == env.get(key) for key, value in observed.items() if key not in UPDATES) and
                all(key in observed for key in env if key not in UPDATES), 'Unrelated boot environment change; retain backups')
        if current['boot_id'] == original['boot_id'] and FLAG.read_text().strip() == '0x5f':
            # The stock flag interface cannot clear a request. Route its consumption
            # through the original normal boot, without loading the staged candidate.
            require((state / 'trial-requested').is_file() and bool(env.get('boot_normal')),
                    'Cannot cancel an unowned request or missing normal boot command')
            route = 'run boot_normal'
            require(all(observed.get(key) == value for key, value in UPDATES.items() if key != 'boot_fastboot') and
                    observed.get('boot_fastboot') in (UPDATES['boot_fastboot'], route),
                    'Unexpected trial handlers; retain backups')
            if not (state / 'cancellation-requested').exists():
                stage_marker(state, 'cancellation-requested')
            set_environment({'boot_fastboot': route})
            require(environment() == dict(observed, boot_fastboot=route), 'Cancellation route readback failed')
            if not (state / 'cancellation-routed').exists():
                stage_marker(state, 'cancellation-routed')
            print('Trial cancellation pending: one-time request now routes to the original normal boot.')
            print('Reboot or power-cycle, reconnect to stock, then run --report to finish restoration.')
            return 1
        assessment = state / 'trial-assessment.json'
        if assessment.exists():
            saved = read_json(assessment)
            require(saved['kernel_sha256'] == original['kernel_sha256'] and
                    saved['candidate_sha256'] == hashlib.sha256((package / 'boot.img').read_bytes()).hexdigest(),
                    'Saved assessment does not match this run')
            result = saved['result']
        else:
            after = read_block(B, SIZE, 5)
            image = (package / 'boot.img').read_bytes()
            result['checks']['outside_log_window_unchanged'] = after[:OFFSET + PAGE] == image[:OFFSET + PAGE]
            tools = slot_tools(package)
            evidence = {}
            for name, final in (('early', False), ('final', True)):
                try:
                    evidence[name] = tools.recover_record(after, final=final).decode('utf-8', errors='replace')
                except ValueError:
                    evidence[name] = ''
                result['checks'][name + '_record'] = bool(evidence[name])
            for name, text in evidence.items():
                path = state / (name + '.log')
                if not path.exists():
                    save_bytes(path, text.encode())
            final = evidence['final']
            result['checks']['checks_completed'] = 'kernel-test-checks-complete' in final
            result['checks']['reboot_attempted'] = 'kernel-test-reboot-requested' in final
            result['checks']['expected_kernel'] = 'kernel-release-' + read_json(package / 'qualification.json')['kernel_build'] in final
            result['checks']['no_kernel_fault_observed'] = bool(final) and not any(term in final for term in
                ('Kernel panic', 'Oops:', 'BUG:', 'WARNING: CPU:'))
            for name, markers in read_json(package / 'qualification.json').get('required_markers', {}).items():
                result['checks'][name] = bool(markers) and all(marker in final for marker in markers)
            result['checks']['new_stock_boot'] = current['boot_id'] != original['boot_id']
            # Commit the assessment before replacing the only on-device trial evidence.
            pending = state / '.trial-assessment.pending'
            if pending.exists():
                pending.unlink()  # No restoration starts until the final assessment is durable.
            baseline.save(pending, {'kernel_sha256': original['kernel_sha256'],
                                   'candidate_sha256': hashlib.sha256(image).hexdigest(), 'result': result})
            os.replace(pending, assessment)
        descriptor = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        trial_progress('Recovery: restoring the inactive kernel and checking the original boot settings.')
        # Restore the complete inactive kernel and logical environment. Never restore raw env bytes.
        write_b(backup)
        set_environment({key: env.get(key) for key in UPDATES})
        require(environment() == env, 'Boot environment restoration failed; retain backups')
        require(baseline.Stock().sha256(A) == original['kernel_sha256']['bootA'], 'Original kernel A changed')
        require(FLAG.read_text().strip() == '0x0', 'One-shot request did not clear')
        result['checks']['original_slots_and_environment_restored'] = True
        result['status'] = 'passed' if all(result['checks'].values()) else 'inconclusive'
        if not result['checks']['outside_log_window_unchanged'] or (result['checks']['final_record'] and not result['checks']['no_kernel_fault_observed']):
            result['status'] = 'failed'
        if (state / 'cancellation-routed').exists():
            result['status'] = 'cancelled'
            result['kernel_checks_status'] = 'not run'
    elif (state / 'blocked.json').exists():
        result['status'] = 'blocked'
        result['preflight'] = read_json(state / 'blocked.json')
    else:
        result['status'] = 'failed' if consent.exists() else 'cancelled'
    return finish_report(package, state, result, manual_recovery)


def finish_report(package, state, result, manual_recovery):
    result.setdefault('kernel_checks_status', result['status'])
    result['recovery'] = {'manual_power_cycle_required': manual_recovery,
                          'automatic_return': 'failed' if manual_recovery else 'not independently determined'}
    if manual_recovery:
        result['status'] = 'failed'
        result['issues'] = ['Automatic return did not restore SSH; a manual power cycle was required.']
    pending = package / '.report.json.pending'
    if pending.exists() or pending.is_symlink():
        pending.unlink()
    baseline.save(pending, result)
    os.replace(pending, package / 'report.json')
    if result['status'] not in ('passed', 'cancelled'):
        pending_zip = package / '.issue.zip.pending'
        if pending_zip.exists() or pending_zip.is_symlink():
            pending_zip.unlink()
        with zipfile.ZipFile(pending_zip, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(package / 'report.json', 'report.json')
            # Explicit files only: private backups/environment are never issue attachments.
            for name in ('baseline.json', 'consent.json', 'early.log', 'final.log', 'blocked.json', 'manual-recovery.json'):
                path = state / name
                if path.is_file() and not path.is_symlink():
                    archive.write(path, name)
        os.replace(package / '.issue.zip.pending', package / 'issue.zip')
    if result['checks'].get('original_slots_and_environment_restored'):
        if not (state / 'restoration-verified').exists():
            stage_marker(state, 'restoration-verified')
        for name in ('bootB.backup', 'env.backup', 'env-redund.backup', 'environment.json'):
            if (state / name).exists():
                (state / name).unlink()
    print_trial_result(result['status'], result['checks'].get('original_slots_and_environment_restored', False))
    return 0 if result['status'] == 'passed' else 1
