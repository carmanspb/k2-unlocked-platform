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

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
if 'BUNDLED_BOOT_SOURCE' not in globals():
    sys.path.insert(0, str(HERE.parents[1] / 'shared'))

import baseline
import pair_storage as storage
import pair_transaction as transaction
from stock_helpers import idle
import stock_wifi
from stock_wifi import network_config, STOCK_CONFIG

UDISK = Path('/mnt/UDISK')
STATE = UDISK / '.k2-unlocked-minimal-trial'
SLOT_OFFSETS = {'bootA': '94208', 'bootB': '126976', 'rootfsA': '159744', 'rootfsB': '774144'}
RADIO_FILES = ('brcmfmac43456-sdio.bin', 'brcmfmac43456-sdio.txt')
require = storage.require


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
    require(executable is not None, 'Boot environment command is unavailable')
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


def wifi_profile(stock):
    iw = shutil.which('iw', path='/usr/sbin:/usr/bin:/sbin:/bin')
    if not Path('/sys/class/net/wlan0').exists():
        return {}
    require(iw is not None, 'Cannot inspect the active Wi-Fi connection')
    link = subprocess.run([iw, 'dev', 'wlan0', 'link'], check=True,
                          capture_output=True, timeout=5).stdout
    if link.strip() == b'Not connected.':
        return {}
    ssids = re.findall(rb'^\s*SSID: ([^\r\n]+)', link, re.M)
    require(link.startswith(b'Connected to ') and len(ssids) == 1 and 1 <= len(ssids[0]) <= 32,
            'Cannot identify the active Wi-Fi profile')
    profile = next((path for path in (Path('/run/k2-unlocked/wpa_supplicant.conf'), STOCK_CONFIG)
                    if path.is_file()), None)
    require(profile is not None, 'The connected network has no reusable local Wi-Fi profile')
    config = read_private(profile, 65536)
    countries = re.findall(rb'^\s*country=([A-Z]{2}|00)\s*$', config, re.M)
    if not countries:
        radio = subprocess.run([iw, 'reg', 'get'], check=True, capture_output=True, timeout=5).stdout
        countries = re.findall(rb'^country ([A-Z]{2}|00):', radio, re.M)[:1]
    require(len(countries) == 1, 'Could not determine the active Wi-Fi regulatory country')
    mac = stock.read('/sys/class/net/wlan0/address', 32)
    require(re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', mac), 'Invalid active Wi-Fi interface')
    seeds = {
        'wpa_supplicant.conf': network_config(config, ssids[0], countries[0]),
        'expected_mac': mac.encode() + b'\n',
        'country': countries[0] + b'\n',
        'interfaces': stock_wifi.INTERFACES,
    }
    radio_files(stock, iw, seeds, mac)
    return seeds


def verify_udisk(stock):
    partition = '/sys/class/block/mmcblk0p14'
    require(stock.read(partition + '/start') == '2209792' and
            stock.read(partition + '/size') == '58861535' and
            'PARTNAME=UDISK' in stock.read(partition + '/uevent').splitlines(),
            'UDISK partition label or geometry differs')
    device = stock.read(partition + '/dev')
    require(re.fullmatch(r'[1-9][0-9]*:[0-9]+', device), 'Invalid UDISK device number')
    expected = os.makedev(*map(int, device.split(':')))
    require(not UDISK.is_symlink() and UDISK.is_mount() and UDISK.stat().st_dev == expected,
            'UDISK must be mounted from the reference partition')


def inventory(stock, boot, config, *, for_write=False):
    boot['verify_devices'](config)
    values = boot['environment'](command=stock_command, config=config)
    normal = boot['selected'](values)
    command = stock.read('/proc/cmdline').split()
    roots = [arg[5:] for arg in command if arg.startswith('root=')]
    require(len(roots) == 1, 'Running root does not identify one slot')
    compatible = stock.read('/proc/device-tree/compatible', binary=True).split(b'\0')
    model = b'creality,k2plus' in compatible
    if not model and Path('/usr/bin/keybox').is_file():
        model = bool(re.fullmatch(r'(?:\[sst\] )?model = F008', stock.command(['/usr/bin/keybox', '-r', 'model'])))
    require(model and b'creality,k2pro' not in compatible and not any(
        arg.startswith('lcm_id=st7701') for arg in command), 'This developer route requires the reference K2 Plus layout')
    partitions, errors = baseline.partition_inventory(stock)
    require(not errors, 'Cannot read stock partition metadata')
    labels = storage.validate_partition_map(partitions)
    require(all(partitions[labels[name]]['start'] == offset for name, offset in SLOT_OFFSETS.items()),
            'Unsupported slot offsets')
    require(labels.get('UDISK') == 'mmcblk0p14', 'Missing reference UDISK partition')
    verify_udisk(stock)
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
    layout.update(normal_slot=normal, running_slot=running)
    require(boot['RTC_FLAG'].read_text().strip() == '0x0', 'A one-time boot request is already active')
    return values, layout


def payloads(directory, digest, normal):
    data = read_private(directory / 'manifest.json', 16384)
    require(digest is None or hashlib.sha256(data).hexdigest() == digest, 'Firmware manifest checksum differs')
    manifest = json.loads(data)
    require(manifest.get('schema') == 1 and manifest.get('profile') in ('minimal-linux', 'system', 'firmware') and
            set(manifest.get('files', {})) == {'boot.img', 'rootfs.ext4'}, 'Unsupported firmware manifest')
    models = manifest.get('models', ['k2-plus'])
    require(isinstance(models, list) and 'k2-plus' in models, 'Firmware package does not support this printer')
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
    if not Path('/etc/k2-unlocked/minimal-linux').is_file():
        idle()
    if os.path.lexists(STATE):
        cleanup(boot, config, template)
        values, layout = inventory(stock, boot, config)
    if values.get('boot_fastboot') != boot['STOCK_FASTBOOT'] or any(key in values for key in boot['STOCK_RUN_KEYS']):
        boot['clear_developer_route'](values, template, command=stock_command,
                                      config=config, runtime=tempfile.gettempdir())
        values, layout = inventory(stock, boot, config)
    return values, layout


def install(directory, digest, boot, config, template, *, once):
    stock = baseline.Stock()
    values, layout = ready(stock, boot, config, template)
    normal = layout['normal_slot']
    require(layout['running_slot'] == normal,
            'Return to the default slot or switch to the running trial before installing')
    require(inventory(stock, boot, config, for_write=True) == (values, layout),
            'Storage or boot state changed before installing')
    target = storage.pair(normal)[0][-1]
    boot['one_shot_route'](values, target, 'developer', template, stock_run=True)
    candidates, _manifest = payloads(directory, digest, normal)
    seeds = wifi_profile(stock)
    if seeds:
        require(not os.path.lexists(stock_wifi.staged_profile(UDISK)), 'A Wi-Fi profile is already staged')
    print(f'Installing into slot {target}; running and default slot {normal}.', flush=True)
    for name, source, size, expected in candidates:
        require(inventory(stock, boot, config, for_write=True) == (values, layout), 'Storage or boot state changed while installing')
        transaction.write_payload(name, normal, source, size, expected,
                                  progress=lambda message: print(message, flush=True))
    require(inventory(stock, boot, config, for_write=True) == (values, layout), 'Boot state changed before selection')
    deploy_slot_switcher()
    if once or seeds:
        STATE.mkdir(mode=0o700)
        if seeds:
            transaction.save(STATE, 'wifi-profile.json', stock_wifi.fingerprints(seeds))
            stock_wifi.publish_staged_profile(UDISK, seeds)
        storage.sync_directory(STATE)
        storage.sync_directory(UDISK)
    if once:
        boot['arm_one_shot'](target, 'developer', template,
                             lambda intent: transaction.save(STATE, 'boot-intent.json',
                                 boot['developer_intent'](intent, values, template, config)),
                             command=stock_command, config=config, runtime=str(STATE),
                             expected_environment=values, stock_run=True)
    else:
        boot['promote'](target, command=stock_command, config=config)
    os.sync()
    stock_command(['reboot'])


def deploy_slot_switcher():
    if 'BUNDLED_SWITCH_SOURCE' in globals():
        source = BUNDLED_SWITCH_SOURCE
    else:
        builder = runpy.run_path(str(HERE.parents[1] / 'platform/build/support/installer_bundle.py'))
        source = builder['switch_source']()
    base = UDISK / '.k2-unlocked'
    directory = base / 'tools'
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
    with tempfile.TemporaryDirectory(prefix='.slot-switch-', dir=directory) as temporary:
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
    print(f'Slot switcher installed at {destination}.', flush=True)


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
def boot_session():
    require(os.geteuid() == 0, 'Run as root')
    with tempfile.TemporaryDirectory(prefix='k2-install-') as work:
        files = Path(work)
        config = files / 'fw_env.config'
        config.write_text('/dev/mmcblk0p2 0x0 0x20000\n/dev/mmcblk0p3 0x0 0x20000\n')
        boot, template = boot_tools(files)
        verify_udisk(baseline.Stock())
        with boot['developer_lock']():
            yield boot, config, template


def execute(args):
    if not args.clear_boot_once:
        command = baseline.Stock().read('/proc/cmdline').split()
        require(not Path('/etc/k2-unlocked').is_dir() and
                not any(arg.startswith('k2_dev_origin=') for arg in command),
                'Reboot into stock Creality firmware before installing K2 Unlocked')
    with boot_session() as (boot, config, template):
        if args.clear_boot_once:
            clear_boot_once(boot, config, template)
        else:
            install(args.image.resolve(), args.sha256, boot, config, template, once=args.boot_once)


def main():
    parser = argparse.ArgumentParser(description='Install K2 firmware into the inactive A/B slot.')
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--boot-once', action='store_true', help='Install into the inactive slot; reboot once without changing the default')
    action.add_argument('--clear-boot-once', action='store_true',
                        help='Clear a consumed developer boot handler without installing, switching, or rebooting')
    action.add_argument('--install', action='store_true', help='Install into the inactive slot, make it default, and reboot')
    parser.add_argument('image', type=Path, nargs='?', default=HERE, help='Firmware package directory (defaults to the script directory)')
    parser.add_argument('--sha256', help='Optional reviewed SHA-256 of manifest.json')
    args = parser.parse_args()
    if not (args.boot_once or args.clear_boot_once or args.install):
        parser.print_help()
        return
    if args.sha256 is not None and not re.fullmatch('[0-9a-f]{64}', args.sha256):
        parser.error('Supply a valid manifest SHA-256')
    try:
        execute(args)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, struct.error) as error:
        parser.exit(1, f'Installation stopped: {error}\n')


if __name__ == '__main__':
    main()
