#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Verify and stage a developer image on the inactive slot for one boot."""
import argparse
import fcntl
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
SUPPORT = HERE / 'support'
sys.path.insert(0, str(SUPPORT if SUPPORT.is_dir() else HERE.parents[1] / 'shared'))

import baseline
import pair_storage as storage
import pair_transaction as transaction
from stock_helpers import idle
import stock_wifi
import slot_integrity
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


def inventory(stock, boot, config):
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
    layout = storage.qualify_layout(partitions, partitions, normal, roots[0], values, mounted, held)
    require(boot['RTC_FLAG'].read_text().strip() == '0x0', 'A one-time boot request is already active')
    return values, layout


def payloads(directory, digest, normal):
    data = read_private(directory / 'minimal-image.json', 16384)
    require(hashlib.sha256(data).hexdigest() == digest, 'Minimal image manifest checksum differs')
    manifest = json.loads(data)
    require(manifest.get('schema') == 1 and manifest.get('profile') == 'minimal-linux' and
            set(manifest.get('files', {})) == {'boot.img', 'rootfs.ext4'}, 'Unsupported developer image manifest')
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
    if manifest.get('layout') == 'squashfs-overlay':
        slot_integrity.verify_manifest(manifest)
    return candidates, manifest


def verify_overlay(payload, source, size, expected, manifest):
    if not slot_integrity.tools_available():
        require(storage.stream_digest(payload, size) == expected,
                'Changed SquashFS slot requires debugfs and e2fsck for read-only verification')
        return
    if manifest.get('immutable_sha256') is not None:
        slot_integrity.verify(payload.fileno(), None, size, manifest, UDISK)
        return
    # Bind the legacy comparison to the reviewed original bytes, not a
    # reopened path whose contents could have changed after preflight.
    with os.fdopen(transaction.source_open(source, size, expected), 'rb') as original:
        slot_integrity.verify(payload.fileno(), original.fileno(), size, manifest, UDISK)


def verify_staged_payloads(stock, boot, config, values, layout, candidates, target, manifest):
    print(f'Verifying the existing inactive slot {target} payloads without rewriting them.', flush=True)
    for name, source, size, expected in candidates:
        require(inventory(stock, boot, config) == (values, layout),
                'Default slot or storage changed while verifying')
        with os.fdopen(storage.block_open(name), 'rb') as payload:
            if name.startswith('rootfs') and manifest.get('layout') == 'squashfs-overlay':
                verify_overlay(payload, source, size, expected, manifest)
            else:
                require(storage.stream_digest(payload, size) == expected,
                        f'Existing inactive payload differs: {name}. For a previously booted '
                        'writable root, use a reviewed snapshot and its manifest.')
    require(inventory(stock, boot, config) == (values, layout),
            'Default slot or storage changed before publishing trial state')


def stage(directory, digest, boot, config, template, *, check, boot_staged=False):
    stock = baseline.Stock()
    values, layout = inventory(stock, boot, config)
    normal = layout['normal_slot']
    target = storage.pair(normal)[0][-1]
    boot['one_shot_route'](values, target, 'developer', template, stock_run=True)
    require(not os.path.lexists(STATE), 'A developer trial is pending. Return to the default slot and run --cleanup')
    candidates, manifest = payloads(directory, digest, normal)
    # A standard Creality or K2 Unlocked session must confirm idle and zero
    # heater targets. The minimal image has no printer-control applications.
    if not Path('/etc/k2-unlocked/minimal-linux').is_file():
        idle()
    seeds = wifi_profile(stock)
    if seeds:
        require(not os.path.lexists(stock_wifi.staged_profile(UDISK)),
                'A Developer Boot Wi-Fi profile is already staged')
    print(f'Default slot {normal}. Trial target {target}. Wi-Fi profile {"available" if seeds else "not connected"}.',
          flush=True)
    if check:
        return
    if boot_staged:
        verify_staged_payloads(stock, boot, config, values, layout, candidates, target, manifest)
    STATE.mkdir(mode=0o700)
    if seeds:
        # Record ownership before publishing the profile consumed by k2-dev-wifi.
        transaction.save(STATE, 'wifi-profile.json', stock_wifi.fingerprints(seeds))
        stock_wifi.publish_staged_profile(UDISK, seeds)
    storage.sync_directory(STATE)
    storage.sync_directory(UDISK)
    if not boot_staged:
        print(f'Replacing the inactive slot {target} kernel and root filesystem.', flush=True)
        for name, source, size, expected in candidates:
            require(inventory(stock, boot, config) == (values, layout),
                    'Default slot or storage changed while staging')
            transaction.write_payload(name, normal, source, size, expected,
                                      progress=lambda message: print(message, flush=True))
    require(inventory(stock, boot, config) == (values, layout), 'Boot state changed before arming the trial')
    boot['arm_one_shot'](target, 'developer', template,
                         lambda intent: transaction.save(STATE, 'boot-intent.json', intent),
                         command=stock_command, config=config, runtime=str(STATE),
                         expected_environment=values, stock_run=True)
    os.sync()
    print(f'Restarting into slot {target} once. Slot {normal} remains the default.', flush=True)
    stock_command(['reboot'])


def cleanup(boot, config, template):
    inventory(baseline.Stock(), boot, config)
    transaction.state_directory(STATE)
    if (STATE / 'boot-intent.json').exists():
        intent = transaction.load(STATE, 'boot-intent.json')
        boot['restore_one_shot'](intent, template, command=stock_command, config=config, runtime=str(STATE))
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true', help='Read-only preflight')
    action.add_argument('--overwrite-inactive', action='store_true', help='Replace the inactive slot and reboot once')
    action.add_argument('--boot-staged', action='store_true',
                        help='Boot verified inactive payloads once without writing them. '
                             'Allow valid SquashFS writable overlay changes.')
    action.add_argument('--cleanup', action='store_true', help='Clear the finished trial after returning to the default')
    parser.add_argument('image', type=Path, nargs='?')
    parser.add_argument('--sha256', help='Reviewed SHA-256 of minimal-image.json')
    args = parser.parse_args()
    try:
        require(os.geteuid() == 0, 'Run as root')
        with tempfile.TemporaryDirectory(prefix='k2-developer-') as work:
            files = Path(work)
            if SUPPORT.is_dir():
                shutil.copyfile(SUPPORT / 'boot-selection', files / 'boot-selection')
                shutil.copyfile(SUPPORT / 'stock-boot-template', files / 'stock-boot-template')
            else:
                root = HERE.parents[1]
                shutil.copyfile(root / 'platform/update/boot-selection', files / 'boot-selection')
                shutil.copyfile(root / 'compatibility-check/runtime/stock-boot-template', files / 'stock-boot-template')
            config = files / 'fw_env.config'
            config.write_text('/dev/mmcblk0p2 0x0 0x20000\n/dev/mmcblk0p3 0x0 0x20000\n')
            boot = runpy.run_path(str(files / 'boot-selection'))
            template = (files / 'stock-boot-template').read_text().strip()
            if args.check:
                require(args.image is not None and re.fullmatch('[0-9a-f]{64}', args.sha256 or ''),
                        'Supply the image directory and its reviewed --sha256')
                stage(args.image.resolve(), args.sha256, boot, config, template, check=True)
                return
            verify_udisk(baseline.Stock())
            flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(UDISK / '.k2-unlocked-minimal-trial.lock', flags, 0o600), 'rb') as lock:
                info = os.fstat(lock.fileno())
                require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1 and
                        stat.S_IMODE(info.st_mode) == 0o600, 'Unsafe developer lock file')
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if args.cleanup:
                    cleanup(boot, config, template)
                else:
                    require(args.image is not None and re.fullmatch('[0-9a-f]{64}', args.sha256 or ''),
                            'Supply the image directory and its reviewed --sha256')
                    stage(args.image.resolve(), args.sha256, boot, config, template,
                          check=False, boot_staged=args.boot_staged)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, struct.error) as error:
        parser.exit(1, f'Developer trial stopped: {error}\n')


if __name__ == '__main__':
    main()
