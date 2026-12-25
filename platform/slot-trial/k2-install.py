#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Install K2 firmware into the inactive A/B slot."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import urllib.request

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
if 'BUNDLED_BOOT_SOURCE' not in globals():
    sys.path.insert(0, str(HERE.parents[1] / 'shared'))

import baseline
import pair_storage as storage
import pair_transaction as transaction
from stock_helpers import idle
import stock_wifi
import installation_files

UDISK = Path('/mnt/UDISK')
STATE = UDISK / '.k2-unlocked-minimal-trial'
SLOT_OFFSETS = {'bootA': '94208', 'bootB': '126976', 'rootfsA': '159744', 'rootfsB': '774144'}
RADIO_FILES = ('brcmfmac43456-sdio.bin', 'brcmfmac43456-sdio.txt')
ACKNOWLEDGMENT = 'I ACCEPT THE RISKS, INCLUDING POTENTIAL DAMAGE'
MINIMUM_STOCK_VERSION = {'k2-plus': (1, 1, 5, 5), 'k2-pro': (1, 1, 8, 0)}
RECOVERY_URL = 'https://github.com/carmanspb/k2-unlocked-platform/blob/main/docs/user-guide/kernel-compatibility.md#recovery'
FLASHING_URL = 'https://wiki.creality.com/en/k2-flagship-series/k2-plus/firmware-flashing'
PRO_RECOVERY_URL = (RECOVERY_URL.removesuffix('#recovery') +
                    '#if-the-original-firmware-still-will-not-start')
COMPATIBILITY_URL = 'https://github.com/carmanspb/k2-unlocked-platform/blob/main/docs/user-guide/kernel-compatibility.md'
SWITCHING_URL = ('https://github.com/carmanspb/k2-unlocked-platform/blob/main/'
                 'docs/architecture/boot-lifecycle.md#manual-installation-and-slot-selection')
require = storage.require


def check_passed(message):
    check = '\033[1;32m✓\033[0m' if sys.stdout.isatty() else '✓'
    print(f'  {check} {message}', flush=True)


def require_unloaded_filament():
    endpoint = ('http://127.0.0.1:7125/printer/objects/query?webhooks=state'
                '&filament_switch_sensor%20filament_sensor=filament_detected')
    unavailable = ('Cannot verify that filament is unloaded. Check that stock Creality firmware '
                   'is ready and its filament sensor is working, then run the same installation command again.')
    try:
        with urllib.request.urlopen(endpoint, timeout=5) as response:
            data = response.read(128 * 1024 + 1)
        require(len(data) <= 128 * 1024, unavailable)
        status = json.loads(data)['result']['status']
        require(status['webhooks']['state'] == 'ready', unavailable)
        detected = status['filament_switch_sensor filament_sensor']['filament_detected']
        require(type(detected) is bool, unavailable)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(unavailable) from error
    require(not detected,
            'Filament is loaded. Please unload the filament using the stock Creality touchscreen '
            'before proceeding, whether using CFS or an external spool. '
            'After unloading finishes, turn off the heaters and run the same installation command again.')


def menu():
    print(f'''                     K2 UNLOCKED INSTALLER

Select an installation mode:

  1. One-time trial
     Boot K2 Unlocked once without changing your default system.
     A subsequent normal reboot returns to your default system.

     If you like K2 Unlocked, follow this guide to make it
     your default system:
     {SWITCHING_URL}

  2. Permanent installation
     Install K2 Unlocked and set it as your default system.

  3. Exit
''')
    while True:
        answer = input('Select an option [1-3]: ').strip()
        if answer in ('1', '2'):
            return answer == '1'
        if answer == '3':
            return None
        print('Select 1, 2, or 3.')


def warning(model):
    def highlight(message):
        return f'\033[1;31m{message}\033[0m' if sys.stdout.isatty() else message

    print(f'''{highlight('WARNING')}

{highlight('Install and use K2 Unlocked at your own risk.')}

Recovery guidelines: {RECOVERY_URL}
USB firmware flashing: {FLASHING_URL if model == 'k2-plus' else PRO_RECOVERY_URL}

No warranty or obligation to repair

The firmware, installation tools and instructions are provided
"as is", without warranty, to the extent permitted by applicable
law. You accept the risks of installing and using this firmware,
including damage to the printer, loss of data and recovery costs.

To the extent permitted by applicable law, the project's authors,
contributors and distributors are not liable for losses or damage
arising from its use and have no obligation to provide support,
recovery, repairs, replacement hardware or compensation, unless
separately agreed in writing or required by law. Reporting a
problem does not create such an obligation.

Before continuing:

  - Complete the compatibility check:
    {COMPATIBILITY_URL}

  - Ensure the printer is idle and all heaters are turned off.
    The installer does not verify this through Moonraker; you are responsible for checking it.
  - Do not disconnect power during installation.

The installer will overwrite the inactive firmware slot.
The currently running firmware slot will be preserved.

Installation and verification may take several minutes.
The printer will automatically reboot after installation.

To start the installation, enter the line below exactly as shown:

{ACKNOWLEDGMENT}
''')
    return input('Acknowledgment: ') == ACKNOWLEDGMENT


def read_private(path, limit):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and 0 < info.st_size <= limit,
                'A required local input is not a bounded root-owned file')
        data = stream.read(limit + 1)
        require(len(data) == info.st_size, 'A local input changed during inspection')
        return data


def stock_command(args):
    executable = shutil.which(Path(args[0]).name, path='/usr/sbin:/usr/bin:/sbin:/bin')
    name = Path(args[0]).name
    purpose = {'wl': 'read Broadcom Wi-Fi settings', 'reboot': 'restart the printer'}.get(
        name, 'access the boot environment')
    require(executable is not None, f'Missing stock command {name} needed to {purpose}')
    return subprocess.run([executable, *args[1:]], check=True, capture_output=True,
                          text=True, timeout=12).stdout


def radio_files(stock, iw, seeds, mac):
    firmware = stock.read('/sys/module/firmware_class/parameters/path', 4096)
    roots = [Path('/lib/firmware/brcm'), Path('/usr/lib/firmware/brcm')]
    if firmware.startswith('/'):
        roots.insert(0, Path(firmware) / 'brcm')
    standard = {
        name: next((root / name for root in roots if (root / name).is_file()), None)
        for name in RADIO_FILES
    }
    standard_pair = all(standard.values())
    require(standard_pair or not any(standard.values()), 'The local Broadcom firmware pair is incomplete')
    if standard_pair and not shutil.which('wl', path='/usr/sbin:/usr/bin:/sbin:/bin'):
        seeds.update(stock_wifi.radio_country_readback(iw))
    else:
        mapping = re.fullmatch(r'([A-Z0-9]{2}) \(([A-Z0-9]{2,3})/([0-9]{1,5})\) [^\r\n]+',
                               stock_command(['wl', 'country']).strip())
        require(mapping is not None and int(mapping[3]) <= 65535,
                'Cannot determine the active stock Broadcom country mapping')
        seeds.update(stock_wifi.radio_country_files(mapping[1].encode(), mapping[2].encode(), int(mapping[3])))
    if standard_pair:
        for name, path in standard.items():
            seeds[name] = read_private(path, 4 * 1024 * 1024)
    else:
        stock_firmware = Path('/lib/firmware/fw_bcm43456c5_ag.bin')
        stock_nvram = Path('/lib/firmware/nvram_ap6256.txt')
        require(stock_firmware.is_file() and stock_nvram.is_file(),
                'Cannot locate the active Broadcom firmware and calibration files')
        nvram = read_private(stock_nvram, 65536)
        require(nvram.startswith(b'#') and b'AP6256_NVRAM' in nvram,
                'Expected AP6256 stock calibration')
        # Preserve board calibration and use the active radio identity and country mapping.
        lines = [line for line in nvram.splitlines()
                 if not re.match(rb'\s*(macaddr|ccode|regrev)\s*=', line)]
        lines.extend((b'macaddr=' + mac.encode(), b'ccode=' + mapping[2].encode(),
                      b'regrev=' + mapping[3].encode()))
        seeds[RADIO_FILES[0]] = read_private(stock_firmware, 4 * 1024 * 1024)
        seeds[RADIO_FILES[1]] = b'\n'.join(lines) + b'\n'


AIC_RADIOS = {'C08D': 'aic8800dc', '0082': 'aic8800D80'}


def aic_radio_files(device, root=Path('/lib/firmware')):
    """Keep only the selected stock radio's local firmware and board data."""
    folder = root / AIC_RADIOS[device]
    chip = folder.name[3:].lower()
    required = {'aic_userconfig_' + chip + '.txt', 'fw_adid_' + chip + '_u02.bin',
                'fw_patch_' + chip + '_u02.bin', 'fw_patch_table_' + chip + '_u02.bin'}
    if device == 'C08D':
        required.update({'fmacfw_patch_8800dc_u02.bin', 'fmacfw_patch_tbl_8800dc_u02.bin',
                         'fmacfw_calib_8800dc_u02.bin'})
    else:
        required.add('fmacfw_8800d80_u02.bin')
    require(folder.is_dir() and not folder.is_symlink(), f'Stock AIC firmware directory unavailable for {folder.name}')
    seeds = {'aic-device': device.encode() + b'\n'}
    total = 0
    for path in sorted(folder.iterdir()):
        if not re.fullmatch(r'(?:fw|fmacfw|lmacfw|aic)_[a-z0-9_]*' + chip +
                            r'[a-z0-9_]*\.(?:bin|txt)', path.name):
            continue
        data = read_private(path, 4 * 1024 * 1024)
        total += len(data)
        require(total <= 16 * 1024 * 1024 and len(seeds) <= 32, 'Stock AIC bundle too large')
        seeds[path.name] = data
    missing = sorted(required - seeds.keys())
    require(not missing, f'Incomplete AIC firmware or calibration files for {folder.name}. Missing ' +
            ', '.join(missing) + '. Check the stock firmware installation before retrying.')
    return seeds


def wifi_radio(stock):
    if not Path('/sys/class/net/wlan0').exists():
        return {}
    iw = shutil.which('iw', path='/usr/sbin:/usr/bin:/sbin:/bin')
    require(iw is not None, 'Cannot inspect the Wi-Fi radio')
    profile = stock_wifi.active_config()
    config = read_private(profile, 65536) if profile else b''
    countries = re.findall(rb'^\s*country=([A-Z]{2}|00)\s*$', config, re.M)
    if not countries:
        radio = subprocess.run([iw, 'reg', 'get'], check=True, capture_output=True, timeout=5).stdout
        countries = re.findall(rb'^country ([A-Z]{2}|00):', radio, re.M)[:1]
    require(len(countries) == 1, 'Could not determine the active Wi-Fi regulatory country')
    mac = stock.read('/sys/class/net/wlan0/address', 32)
    require(re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', mac), 'Invalid active Wi-Fi interface')
    seeds = {
        'expected_mac': mac.encode() + b'\n',
        'country': countries[0] + b'\n',
    }
    alias = stock.read('/sys/class/net/wlan0/device/modalias', 128)
    match = re.fullmatch(r'sdio:c[0-9A-Fa-f]{2}vC8A1d(C08D|0082)', alias, re.I)
    if match:
        seeds.update(aic_radio_files(match[1].upper()))
    else:
        detected = alias if re.fullmatch(r'sdio:c[0-9a-fA-F]{2}v[0-9a-fA-F]{4}d[0-9a-fA-F]{4}', alias) else 'unknown'
        require(alias == 'sdio:c00v02D0dA9BF', f'Unsupported SDIO radio {detected}. '
                'Expected Broadcom 02D0:A9BF or AIC C8A1:C08D or C8A1:0082. Share the SDIO ID for review.')
        radio_files(stock, iw, seeds, mac)
    return seeds


def verify_udisk(stock, expected=None, model='k2-plus'):
    partition = '/sys/class/block/mmcblk0p14'
    reference = {'start': '2209792', 'size': '58861535'}
    geometry = expected if model == 'k2-pro' else reference
    require(stock.read(partition + '/start') == geometry['start'] and
            stock.read(partition + '/size') == geometry['size'] and
            'PARTNAME=UDISK' in stock.read(partition + '/uevent').splitlines(),
            'UDISK partition label or geometry differs')
    device = stock.read(partition + '/dev')
    require(re.fullmatch(r'[1-9][0-9]*:[0-9]+', device), 'Invalid UDISK device number')
    expected = os.makedev(*map(int, device.split(':')))
    require(not UDISK.is_symlink() and UDISK.is_mount() and UDISK.stat().st_dev == expected,
            'UDISK must be mounted from the reference partition')


def detect_model(stock, command):
    compatible = stock.read('/proc/device-tree/compatible', binary=True).split(b'\0')
    tree_models = {model for identity, model in ((b'creality,k2plus', 'k2-plus'),
                                                  (b'creality,k2pro', 'k2-pro'))
                   if identity in compatible}
    require(len(tree_models) <= 1, 'Device tree identifies conflicting printer models')
    unlocked = Path('/etc/k2-unlocked').is_dir() or any(
        arg in ('k2_dev_origin=A', 'k2_dev_origin=B') for arg in command)
    if unlocked:
        require(len(tree_models) == 1, 'Unlocked device tree lacks a qualified printer model')
        model = next(iter(tree_models))
    else:
        factory = stock.command(['/usr/bin/keybox', '-r', 'model'])
        records = re.findall(r'(?m)^(?:\[sst\] )?model = (F008|F012)$', factory)
        require(len(records) == 1, 'Factory model is missing, ambiguous, or unsupported')
        model = {'F008': 'k2-plus', 'F012': 'k2-pro'}[records[0]]
        require(not tree_models or model in tree_models,
                'Factory model disagrees with the stock device tree')
    try:
        selected = baseline.panel_model(command)
    except ValueError as error:
        supported = sorted(baseline.PLUS_PANELS) if model == 'k2-plus' else [
            'st7701_9bit_mipi_tjc_480_800', 'nv3049_mipi_tjc39_480_800']
        raise ValueError(f'{error} for {model}. Expected one of ' + ', '.join(supported) +
                         '. Share the stock LCD identifier before retrying.') from error
    require(model == selected, f'Factory model {model} disagrees with the stock panel selector for {selected}')
    return model


def qualified_partitions(stock, model):
    partitions, errors = baseline.partition_inventory(stock)
    require(not errors, 'Cannot read stock partition metadata')
    labels = storage.validate_partition_map(partitions)
    require(all(partitions[labels[name]]['start'] == offset for name, offset in SLOT_OFFSETS.items()),
            'Unsupported slot offsets')
    require(labels.get('UDISK') == 'mmcblk0p14', 'Missing reference UDISK partition')
    verify_udisk(stock, partitions[labels['UDISK']], model)
    return partitions, labels


def inventory(stock, boot, config, *, for_write=False):
    boot['verify_devices'](config)
    values = boot['environment'](command=stock_command, config=config)
    normal = boot['selected'](values)
    command = stock.read('/proc/cmdline').split()
    roots = [arg[5:] for arg in command if arg.startswith('root=')]
    require(len(roots) == 1, 'Running root does not identify one slot')
    model = detect_model(stock, command)
    partitions, labels = qualified_partitions(stock, model)
    mounted, held = storage.block_usage(stock)
    running = {'/dev/mmcblk0p6': 'A', '/dev/mmcblk0p7': 'B'}.get(roots[0])
    require(running is not None, 'Running root does not match a qualified slot')
    if for_write:
        require(running == normal, 'Return to the default slot or switch to the running trial before installing')
        require(not any(arg.startswith('k2_dev_origin=') for arg in command),
                'Reboot after switching a running trial before installing another image')
        for name in storage.pair(normal):
            require(stock.read(f'/sys/class/block/{labels[name]}/ro') == '0',
                    'Inactive payload is read-only; reboot before installing')
        layout = storage.qualify_layout(partitions, partitions, running, roots[0], values, mounted, held)
    else:
        require(partitions[labels['rootfs' + running]]['dev'] in mounted, 'Running root partition is not mounted')
        canonical = json.dumps(partitions, sort_keys=True, separators=(',', ':')).encode()
        layout = {'inactive_payloads': list(storage.pair(running)),
                  'layout_sha256': hashlib.sha256(canonical).hexdigest()}
    layout.update(normal_slot=normal, running_slot=running, model=model)
    require(boot['read_rtc_flag']() == '0x0', 'A one-time boot request is already active')
    return values, layout


def payloads(directory, digest, normal, model):
    data = read_private(directory / 'manifest.json', 16384)
    require(digest is None or hashlib.sha256(data).hexdigest() == digest, 'Firmware manifest checksum differs')
    manifest = json.loads(data)
    require(manifest.get('schema') == 1 and manifest.get('profile') in ('minimal-linux', 'system', 'firmware') and
            set(manifest.get('files', {})) == {'boot.img', 'rootfs.ext4'}, 'Unsupported firmware manifest')
    models = manifest.get('models')
    require(isinstance(models, list) and model in models,
            'Firmware package does not support this printer')
    candidates = []
    for slot_file, filename in zip(storage.pair(normal), ('boot.img', 'rootfs.ext4')):
        size = storage.PAYLOADS[slot_file][1]
        expected = manifest['files'][filename]
        source = directory / filename
        with os.fdopen(transaction.source_open(source, size, expected), 'rb') as stream:
            if filename == 'boot.img':
                require(stream.read(8) == b'ANDROID!', 'Expected an Android boot image')
            else:
                stream.seek(1024)
                superblock = stream.read(1024)
                blocks, = struct.unpack_from('<I', superblock, 4)
                shift, = struct.unpack_from('<I', superblock, 24)
                require(superblock[56:58] == b'\x53\xef' and shift <= 2 and blocks << (10 + shift) == size,
                        'Ext4 image geometry differs from the inactive root filesystem')
        candidates.append((slot_file, source, size, expected))
    return candidates, manifest


def ready(stock, boot, config, template):
    values, layout = inventory(stock, boot, config)
    if os.path.lexists(STATE):
        cleanup(boot, config, template)
        values, layout = inventory(stock, boot, config)
    if values.get('boot_fastboot') != boot['STOCK_FASTBOOT'] or any(key in values for key in boot['STOCK_RUN_KEYS']):
        boot['clear_developer_route'](values, template, command=stock_command,
                                      config=config, runtime=tempfile.gettempdir())
        values, layout = inventory(stock, boot, config)
    return values, layout


def verify_install_origin(layout, boot, *, once):
    require(layout['running_slot'] == layout['normal_slot'],
            'Return to the default slot or switch to the running trial before installing')
    if once:
        require(boot['RTC_FLAG'].read_text().strip() == '0x0', 'Legacy RTC arming interface is not clear')


def prepare_radio_inputs(stock, manifest):
    developer = manifest.get('profile') == 'minimal-linux'
    target = (stock_wifi.staged_profile(UDISK) if developer else stock_wifi.staged_radio(UDISK))
    if developer:
        require(not os.path.lexists(target),
                'An earlier Developer Boot Wi-Fi profile remains; complete its cleanup before reinstalling')
    existing = () if developer else (target, target.with_name('radio'))
    if any(os.path.lexists(path) for path in existing):
        return target, {}
    print('Preparing Wi-Fi firmware and settings...', flush=True)
    seeds = wifi_radio(stock)
    if developer and "aic-device" in seeds:
        return target, {}
    if developer and seeds:
        connection = stock_wifi.connection_profile(seeds['country'].strip(), required=False)
        if not connection:
            return target, {}
        seeds.update(connection)
    return target, seeds


def create_trial_state():
    STATE.mkdir(mode=0o700)
    storage.sync_directory(STATE)
    storage.sync_directory(UDISK)


def stage_radio_inputs(target, seeds, *, once):
    profile = bool(seeds) and target == stock_wifi.staged_profile(UDISK)
    if once or profile:
        create_trial_state()
    if not seeds:
        return
    if profile:
        transaction.save(STATE, 'wifi-profile.json', stock_wifi.fingerprints(seeds))
    stock_wifi.publish_wifi_bundle(UDISK, target, seeds)


def arm_boot_once(boot, config, template, target, values):
    boot['arm_one_shot'](target, 'developer', template,
                         lambda intent: transaction.save(STATE, 'boot-intent.json',
                             boot['developer_intent'](intent, values, template, config)),
                         command=stock_command, config=config, runtime=str(STATE),
                         expected_environment=values, stock_run=True)


def install(directory, digest, boot, config, template, *, once):
    stock = baseline.Stock()
    values, layout = ready(stock, boot, config, template)
    normal = layout['normal_slot']
    verify_install_origin(layout, boot, once=once)
    require(inventory(stock, boot, config, for_write=True) == (values, layout),
            'Storage or boot state changed before installing')
    target = storage.pair(normal)[0][-1]
    boot['one_shot_route'](values, target, 'developer', template, stock_run=True)
    check_passed('Inactive installation slot is available')
    print('Checking firmware images and checksums...', flush=True)
    candidates, manifest = payloads(directory, digest, normal, layout['model'])
    receipt, record = installation_files.prepare(UDISK, directory, manifest, target)
    check_passed('Firmware images verified')
    staged_radio, seeds = prepare_radio_inputs(stock, manifest)
    print(f'Installing into slot {target}; running and default slot {normal}.', flush=True)
    for name, source, size, expected in candidates:
        print(f'Firmware image: {source.name} ({size / (1024 * 1024):,.1f} MiB) -> {name}', flush=True)
        require(inventory(stock, boot, config, for_write=True) == (values, layout), 'Storage or boot state changed while installing')
        transaction.write_payload(name, normal, source, size, expected,
                                  progress=lambda message: print(message, flush=True))
    require(inventory(stock, boot, config, for_write=True) == (values, layout), 'Boot state changed before selection')
    # Full firmware restores both shared tools from its trusted root at startup.
    if manifest.get('profile') != 'firmware':
        deploy_slot_switcher()
    installation_files.installed(receipt, record)
    stage_radio_inputs(staged_radio, seeds, once=once)
    if once:
        arm_boot_once(boot, config, template, target, values)
    else:
        boot['promote'](target, command=stock_command, config=config, runtime=Path(config).parent)
    os.sync()
    print('Installation completed successfully.', flush=True)
    if once:
        print(f'Rebooting into slot {target} for a one-time trial.\n'
              f'Slot {normal} remains the default boot slot.', flush=True)
    else:
        print(f'Slot {target} is now the default boot slot.\n'
              'Rebooting into K2 Unlocked.', flush=True)
    stock_command(['reboot'])


def deploy_slot_switcher():
    if 'BUNDLED_SWITCH_SOURCE' in globals():
        source = BUNDLED_SWITCH_SOURCE
    else:
        builder = runpy.run_path(str(HERE.parents[1] / 'platform/build/support/installer_bundle.py'))
        source = builder['switch_source']()
    base = UDISK / '.k2-unlocked'
    directory = base / 'tools'
    stock_wifi.ensure_staging_parent(base, 0o711)
    for path in (base, directory):
        path.mkdir(mode=0o755, exist_ok=True)
        info = path.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o022,
                f'Unsafe slot switcher directory: {path}')
    destination = directory / 'k2-switch.py'
    if os.path.lexists(destination):
        info = destination.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1 and
                not info.st_mode & 0o022, 'Unsafe existing slot switcher')
    workspace = UDISK / 'k2-unlocked/installation'
    with installation_files.staging(workspace if workspace.is_dir() else directory) as temporary:
        staged = Path(temporary) / destination.name
        with staged.open('x', encoding='utf-8') as stream:
            os.fchmod(stream.fileno(), 0o644)
            stream.write(source)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, destination)
    storage.sync_directory(directory)
    storage.sync_directory(base)
    storage.sync_directory(UDISK)
    deploy_cleanup_tool(directory)
    print(f'Slot switcher installed at {destination}.', flush=True)


def deploy_cleanup_tool(directory):
    if 'BUNDLED_CLEANUP_SOURCE' in globals():
        source = BUNDLED_CLEANUP_SOURCE
    else:
        builder = runpy.run_path(str(HERE.parents[1] / 'platform/build/support/installer_bundle.py'))
        source = builder['cleanup_source']()
    destination = directory / 'k2-cleanup.py'
    if os.path.lexists(destination):
        info = destination.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1
                and not info.st_mode & 0o022, 'Unsafe existing installation cleanup tool')
    workspace = UDISK / 'k2-unlocked/installation'
    with installation_files.staging(workspace if workspace.is_dir() else directory) as temporary:
        staged = Path(temporary) / destination.name
        with staged.open('x', encoding='utf-8') as stream:
            os.fchmod(stream.fileno(), 0o644)
            stream.write(source)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, destination)
    storage.sync_directory(directory)


def restore_boot_intent(boot, config, template, normal):
    intent = transaction.load(transaction.state_directory(STATE), 'boot-intent.json')
    require(isinstance(intent, dict) and intent.get('mode') == 'developer' and
            intent.get('slot') == storage.pair(normal)[0][-1], 'No matching developer boot intent')
    if 'device_sha256' in intent:
        boot['restore_developer_intent'](intent, normal, command=stock_command,
                                         config=config, runtime=str(STATE))
    else:
        boot['restore_one_shot'](intent, template, command=stock_command, config=config, runtime=str(STATE))


def clear_boot_once(boot, config, template):
    values, layout = inventory(baseline.Stock(), boot, config, for_write=True)
    if not Path('/etc/k2-unlocked/minimal-linux').is_file():
        idle()
    normal = layout['normal_slot']
    if values.get('boot_fastboot') != boot['STOCK_FASTBOOT'] or any(key in values for key in boot['STOCK_RUN_KEYS']):
        restore_boot_intent(boot, config, template, normal)
    print(f'One-time developer boot handler is clear. Default slot: {normal}.', flush=True)


def cleanup(boot, config, template):
    _, layout = inventory(baseline.Stock(), boot, config)
    transaction.state_directory(STATE)
    if (STATE / 'boot-intent.json').exists():
        restore_boot_intent(boot, config, template, layout['normal_slot'])
    wifi = STATE / 'wifi'
    if wifi.exists() or wifi.is_symlink():
        transaction.state_directory(wifi)
        allowed = {'expected_mac', 'wpa_supplicant.conf', *RADIO_FILES}
        require(all(path.name in allowed and path.is_file() and not path.is_symlink() for path in wifi.iterdir()),
                'Developer Wi-Fi directory contains unexpected files')
        for path in wifi.iterdir():
            path.unlink()
        wifi.rmdir()
    profile_record = STATE / 'wifi-profile.json'
    if os.path.lexists(profile_record):
        stock_wifi.clean_staged_profile(UDISK, transaction.load(STATE, profile_record.name))
        profile_record.unlink()
    (STATE / 'boot-intent.json').unlink(missing_ok=True)
    STATE.rmdir()
    storage.sync_directory(UDISK)


def boot_tools(files):
    if 'BUNDLED_BOOT_SOURCE' in globals():
        boot = {'__name__': 'k2_boot_selection', '__file__': str(files / 'boot-selection')}
        exec(compile(BUNDLED_BOOT_SOURCE, '<boot-selection>', 'exec'), boot)
        return boot, BUNDLED_BOOT_TEMPLATE
    root = HERE.parents[1]
    return (runpy.run_path(str(root / 'platform/update/boot-selection')),
            (root / 'compatibility-check/runtime/stock-boot-template').read_text().strip())


@contextmanager
def boot_session(report=None):
    require(os.geteuid() == 0, 'Run as root')
    with tempfile.TemporaryDirectory(prefix='k2-install-') as work:
        files = Path(work)
        config = files / 'fw_env.config'
        config.write_text('/dev/mmcblk0p2 0x0 0x20000\n/dev/mmcblk0p3 0x0 0x20000\n')
        boot, template = boot_tools(files)
        stock = baseline.Stock()
        model = detect_model(stock, stock.read('/proc/cmdline').split())
        if report:
            report(f'Printer model: {model}')
        qualified_partitions(stock, model)
        if report:
            report('Partition layout and UDISK mount')
        with boot['developer_lock']():
            yield boot, config, template


def eligibility():
    print('Checking installation prerequisites...', flush=True)
    require(os.geteuid() == 0, 'Run as root')
    check_passed('Root access')
    stock = baseline.Stock()
    command = stock.read('/proc/cmdline').split()
    require(not Path('/etc/k2-unlocked').is_dir() and
            not any(arg.startswith('k2_dev_origin=') for arg in command),
            'Reboot into stock Creality firmware before installing K2 Unlocked')
    check_passed('Running stock Creality firmware')
    with boot_session(report=check_passed) as (boot, config, _template):
        values, layout = inventory(stock, boot, config)
    check_passed(f'Boot environment and running slot {layout["running_slot"]}')
    version = values.get('version')
    require(isinstance(version, str) and re.fullmatch(r'V?[0-9]+(?:\.[0-9]+){2,3}', version),
            'Cannot determine the stock Creality firmware version')
    parts = tuple(map(int, version.removeprefix('V').split('.')))
    normalized = parts + (0,) if len(parts) == 3 else parts
    model = layout['model']
    minimum = MINIMUM_STOCK_VERSION[model]
    needed = '.'.join(map(str, minimum))
    printer = {'k2-plus': 'K2 Plus', 'k2-pro': 'K2 Pro'}[model]
    require(normalized >= minimum,
            f'{printer} has stock Creality firmware version {version}. This installer requires {needed} or later. '
            'Update stock firmware for this model and run the compatibility check again.')
    check_passed(f'Supported stock firmware version: {version}')
    require_unloaded_filament()
    check_passed('Filament is unloaded')
    print('Prerequisite checks passed.\n', flush=True)
    return layout['model']


def execute(args):
    if not args.clear_boot_once:
        model = eligibility()
        if not (args.boot_once or args.install):
            choice = menu()
            if choice is None:
                return
            args.boot_once = choice
        if not warning(model):
            print('Installation canceled.')
            return
        require_unloaded_filament()
        print('\nPreparing the installation...', flush=True)
    with boot_session() as (boot, config, template):
        if args.clear_boot_once:
            clear_boot_once(boot, config, template)
        else:
            with installation_files.locked(UDISK / 'k2-unlocked/installation'):
                install(args.image.resolve(), args.sha256, boot, config, template, once=args.boot_once)


def main():
    parser = argparse.ArgumentParser(description='Install K2 firmware into the inactive A/B slot.')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--hardware-report', action='store_true',
                        help='Show shareable hardware details without installing or rebooting')
    action.add_argument('--boot-once', action='store_true', help='Install into the inactive slot; reboot once without changing the default')
    action.add_argument('--clear-boot-once', action='store_true',
                        help='Clear a consumed developer boot handler without installing, switching, or rebooting')
    action.add_argument('--install', action='store_true', help='Install into the inactive slot, make it default, and reboot')
    parser.add_argument('image', type=Path, nargs='?', default=HERE, help='Firmware package directory (defaults to the script directory)')
    parser.add_argument('--sha256', help='Optional reviewed SHA-256 of manifest.json')
    args = parser.parse_args()
    if args.sha256 is not None and not re.fullmatch('[0-9a-f]{64}', args.sha256):
        parser.error('Supply a valid manifest SHA-256')
    if args.hardware_report:
        print(baseline.running_report(baseline.Stock()))
        return
    snapshot = None
    try:
        if not args.clear_boot_once and os.geteuid() == 0:
            snapshot = baseline.support_snapshot(baseline.Stock())
        execute(args)
    except (EOFError, KeyboardInterrupt):
        print('\nInstallation canceled.')
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, struct.error) as error:
        if snapshot is not None:
            print(baseline.support_report(snapshot, 'Installation stopped', error), flush=True)
        parser.exit(1, f'Installation stopped: {error}\n')


if __name__ == '__main__':
    main()
