"""Stock CLI adapter for a physically qualified shared-image trial."""
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import zipfile

import baseline
import kernel_test
import pair_storage as storage
import pair_transaction as transaction
import shared_transaction
import workflow as stock_workflow

PURPOSE = 'shared-kernel-compatibility-trial'
WARNING_FILE = 'WARNING-PAIRED.txt'


def inputs(package):
    package = transaction.state_directory(package)
    storage.require(package == Path('/mnt/UDISK/k2-unlocked/kernel-test'),
                    'Shared trials require the default private UDISK installation')
    release = stock_workflow.read_json(package / 'release.json')
    stock = baseline.Stock()
    model = kernel_test.shared_preflight(release, stock)
    record = transaction.load(package, 'shared-qualification.json')
    storage.require(record.get('schema') == 1 and
                    record.get('kernel_sha256') == release['kernel']['sha256'] and
                    record.get('rootfs_sha256') == release['files']['rootfs.squashfs'],
                    'No matching shared trial and recovery qualification')
    qualification = record['models'][model]
    storage.require(qualification.get('recovery_verified') is True,
                    'Stock recovery was not verified for this model')
    storage.require(qualification['normal_slot'] in ('A', 'B'), 'Invalid qualified default slot')
    partitions = qualification['stock']['partitions']
    entries = [fields for fields in partitions.values() if fields.get('label') == 'UDISK']
    storage.require(len(entries) == 1 and package.stat().st_dev ==
                    os.makedev(*map(int, entries[0]['dev'].split(':'))),
                    'Trial installation is outside its qualified UDISK filesystem')
    return release, model, qualification


def guard(package, state, model, qualification):
    stock = baseline.Stock()
    current = baseline.capture(stock)
    expected = qualification['stock']
    storage.require(not current['errors'] and all(current[key] == expected[key]
                    for key in ('model', 'compatible', 'kernel', 'partitions')),
                    'Running stock firmware or geometry differs from qualification')
    original = transaction.load(state, 'shared-stock.json')
    storage.require(current['serial_number'] == original['serial_number'],
                    'Trial state belongs to a different printer')
    current_model = kernel_test.shared_preflight(stock_workflow.read_json(package / 'release.json'), stock)
    storage.require(current_model == model, 'Stock model changed during the trial')
    mounted, held = storage.block_usage(stock)
    layout = storage.qualify_layout(current['partitions'], expected['partitions'],
                                    original['normal_slot'], current['root'],
                                    current['boot_settings'], mounted, held)
    signatures = transaction.inventory_hashes()
    storage.require(signatures['boot' + layout['normal_slot']] == expected['active_boot_sha256']
                    and baseline.tree_fingerprint(Path('/sys/firmware/fdt').read_bytes())
                    == expected['tree_fingerprint'], 'Stock boot payload or hardware tree changed')
    stock_workflow.idle()
    return dict(normal_slot=layout['normal_slot'], serial_number=current['serial_number'],
                layout_sha256=layout['layout_sha256'], payload_sha256=signatures)


def check_logging_parent(package):
    transaction.state_directory(package.parent)


def preflight(package, state):
    release, model, qualification = inputs(package)
    boot = runpy.run_path(str(package / 'boot-selection.py'))
    config = package / 'fw_env.config'
    boot['verify_devices'](config)
    config_values = boot['environment'](config=config)
    normal = boot['selected'](config_values)
    stock = baseline.capture()
    storage.require(normal == qualification['normal_slot'], 'Unqualified default slot for this model')
    storage.require(config_values.get('setargs_nand') == qualification['boot_template'],
                    'Stock boot arguments differ from qualification')
    storage.require(boot['RTC_FLAG'].read_text().strip() == '0x0',
                    'Unexpected stock one-time boot state')
    transaction.save(state, 'shared-stock.json', {'serial_number': stock['serial_number'],
                     'normal_slot': normal, 'environment_sha256': boot['environment_digest'](config_values)})
    guard(package, state, model, qualification)
    kernel_test.shared_payloads(package, release, normal)
    return dict(safe_to_trial=True, model=model, serial_number=stock['serial_number'],
                mac_address=stock['network']['wlan0']['address'], kernel_build=release['kernel']['release'])


def start(package, state, receipt):
    release, model, qualification = inputs(package)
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
    storage.require(boot['environment_digest'](boot['environment'](config=config)) == original['environment_sha256'],
                    'Stock boot environment changed after preflight')
    candidates = kernel_test.shared_payloads(package, release, original['normal_slot'])

    def check():
        check_logging_parent(package)
        sample = guard(package, state, model, qualification)
        storage.require(boot['RTC_FLAG'].read_text().strip() == '0x0' and
                        boot['environment_digest'](boot['environment'](config=config)) == original['environment_sha256'],
                        'Stock boot environment or one-time request changed before staging')
        return sample

    def arm(slot, mode):
        check()
        boot['arm_one_shot'](slot, mode, qualification['boot_template'],
                             lambda intent: transaction.save(state, 'shared-boot-intent.json', intent),
                             config=config, runtime=str(state))

    shared_transaction.start(state, check, candidates,
                             model, release['kernel']['release'], arm)
    subprocess.Popen(['/sbin/reboot'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return 0


def report(package, state, manual_recovery=False):
    _, model, qualification = inputs(package)
    boot = runpy.run_path(str(package / 'boot-selection.py'))
    config = package / 'fw_env.config'
    boot['verify_devices'](config)
    original = transaction.load(state, 'shared-stock.json')

    def reconcile(slot, mode):
        try:
            intent = transaction.load(state, 'shared-boot-intent.json')
        except FileNotFoundError:
            storage.require(verify_environment(), 'Unowned stock boot request')
            return
        storage.require((intent['slot'], intent['mode']) == (slot, mode), 'Boot journal disagrees with trial')
        boot['restore_one_shot'](intent, qualification['boot_template'], config=config, runtime=str(state))
        storage.require(verify_environment(), 'Original stock boot settings did not verify')

    def verify_environment():
        values = boot['environment'](config=config)
        return (boot['RTC_FLAG'].read_text().strip() == '0x0' and
                boot['environment_digest'](values) == original['environment_sha256'])

    def check():
        return guard(package, state, model, qualification)

    def verify_stock():
        check()
        return verify_environment()

    result = shared_transaction.report(state, check, reconcile, verify_stock, manual_recovery=manual_recovery)
    if result['status'] != 'passed':
        archive = state / 'issue.zip'
        if not archive.exists():
            data = io.BytesIO()
            with zipfile.ZipFile(data, 'w', compression=zipfile.ZIP_DEFLATED) as bundle:
                bundle.writestr('result.json', json.dumps(result, indent=2) + '\n')
                try:
                    log = shared_transaction.read_evidence(state)
                except (OSError, ValueError):
                    log = b''
                if log:
                    bundle.writestr('trial.log', log)
            transaction.publish(state, archive.name, data.getvalue())
        stock_workflow.trial_progress(f'Review {archive} before attaching it to a compatibility issue.')
    shared_transaction.discard_restored_backups(state, check)
    stock_workflow.trial_progress('Restoration verified. The original firmware is running.')
    stock_workflow.trial_progress('Kernel compatibility result: ' + result['status'].upper())
    return 0 if result['status'] == 'passed' else 1
