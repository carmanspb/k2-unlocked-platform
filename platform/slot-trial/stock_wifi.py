# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Provision the currently associated stock WPA-PSK network privately."""
# SPDX-License-Identifier: GPL-2.0-only
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import tempfile

import pair_storage as storage
import pair_transaction as transaction

STOCK_CONFIG = Path('/etc/wifi/wpa_supplicant/wpa_supplicant.conf')
RUNTIME_CONFIG = Path('/run/k2-unlocked/wpa_supplicant.conf')
RADIO = ('country', 'expected_mac', 'brcmfmac43456-sdio.bin', 'brcmfmac43456-sdio.txt',
         'radio-country.get', 'radio-country.expected')
RADIO_COUNTRY_REQUEST = struct.pack('<5I', 262, 12, 20, 0, 0) + b'country\0'
INTERFACES = (b'auto lo\niface lo inet loopback\nauto wlan0\niface wlan0 inet dhcp\n'
              b'    wifi-config-path /run/k2-unlocked/wpa_supplicant.conf\n')


def radio_country_files(country, code, revision):
    """Encode the brcmfmac country query and the observed stock mapping."""
    payload = country.ljust(4, b'\0') + struct.pack('<I', revision) + code.ljust(4, b'\0')
    # The response carries the data attribute followed by its length.
    expected = struct.pack('<2H', 16, 2) + payload + struct.pack('<3H', 6, 1, 12) + b'\0\0'
    return {'radio-country.get': RADIO_COUNTRY_REQUEST, 'radio-country.expected': expected}


def radio_country_readback(iw):
    """Capture the country mapping from a running brcmfmac interface."""
    with tempfile.TemporaryDirectory(prefix='k2-radio-country-') as directory:
        request = Path(directory) / 'radio-country.get'
        request.write_bytes(RADIO_COUNTRY_REQUEST)
        reply = subprocess.run(
            [iw, 'dev', 'wlan0', 'vendor', 'recvbin', '0x001018', '0x1', str(request)],
            check=True, capture_output=True, timeout=5,
        ).stdout
    storage.require(len(reply) == 24, 'Unexpected Broadcom radio country reply size')
    country, revision, code = struct.unpack_from('<4sI4s', reply, 4)
    country, code = country.rstrip(b'\0'), code.rstrip(b'\0')
    storage.require(re.fullmatch(rb'[A-Z0-9]{2}', country)
                    and re.fullmatch(rb'[A-Z0-9]{2,3}', code) and revision <= 65535,
                    'Invalid Broadcom radio country mapping')
    files = radio_country_files(country, code, revision)
    storage.require(files['radio-country.expected'] == reply, 'Invalid Broadcom radio country reply')
    return files


def quoted(value):
    match = re.fullmatch(rb'"([^"\\\r\n]*)"', value)
    if match is None:
        raise ValueError('Unsupported quoted stock Wi-Fi setting')
    return match[1]


def network_config(source, ssid, country):
    blocks = re.findall(rb'^\s*network\s*=\s*\{\s*\n(.*?)^\s*\}', source, re.M | re.S)
    keys = []
    for block in blocks:
        def fields(name):
            return re.findall(rb'^\s*' + name + rb'\s*=\s*([^\r\n]+)', block, re.M)

        names = fields(b'ssid')
        if len(names) != 1:
            continue
        name = names[0].strip()
        if name.startswith(b'"'):
            name = quoted(name)
        elif re.fullmatch(rb'(?:[0-9a-fA-F]{2}){1,32}', name):
            name = bytes.fromhex(name.decode())
        else:
            continue
        if name != ssid:
            continue
        modes = fields(b'key_mgmt')
        psk = fields(b'psk')
        storage.require((not modes or [mode.strip() for mode in modes] == [b'WPA-PSK']) and len(psk) == 1,
                        'The active network is not a supported WPA-PSK profile')
        key = psk[0].strip()
        if not re.fullmatch(rb'[0-9a-fA-F]{64}', key):
            secret = quoted(key)
            storage.require(8 <= len(secret) <= 63, 'Invalid stock WPA passphrase length')
            key = hashlib.pbkdf2_hmac('sha1', secret, ssid, 4096, 32).hex().encode()
        keys.append(key.lower())
    storage.require(len(keys) == 1, 'Could not find one unique credential for the active Wi-Fi network')
    return (b'country=' + country + b'\nupdate_config=0\nnetwork={\n    ssid='
            + ssid.hex().encode() + b'\n    psk=' + keys[0] + b'\n    key_mgmt=WPA-PSK\n}\n')


def active_config():
    """Prefer the running K2 Unlocked profile, falling back to stock firmware."""
    return next((path for path in (RUNTIME_CONFIG, STOCK_CONFIG) if path.is_file()), None)


def connection_profile(country, *, required=True):
    associated = subprocess.run(['/usr/sbin/iw', 'dev', 'wlan0', 'link'], check=True,
                                capture_output=True, timeout=5).stdout
    if not required and associated.strip() == b'Not connected.':
        return {}
    ssids = re.findall(rb'^\s*SSID: ([^\r\n]+)', associated, re.M)
    storage.require(associated.startswith(b'Connected to ') and len(ssids) == 1 and
                    1 <= len(ssids[0]) <= 32, 'wlan0 is not associated to a supported network')
    profile = active_config()
    storage.require(profile is not None, 'Active Wi-Fi settings are unavailable')
    info = profile.stat()
    storage.require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and 0 < info.st_size <= 65536,
                    'Active Wi-Fi settings are unavailable')
    return {'wpa_supplicant.conf': network_config(profile.read_bytes(), ssids[0], country),
            'interfaces': INTERFACES}


def files(radio, current):
    transaction.state_directory(radio)
    seeds = {}
    for name in RADIO:
        path = radio / name
        info = path.lstat()
        storage.require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1 and
                        stat.S_IMODE(info.st_mode) == 0o600 and 0 < info.st_size <= 4 * 1024 * 1024,
                        'Invalid private Wi-Fi radio input: ' + name)
        seeds[name] = path.read_bytes()
    observed_mac = current.get('network', {}).get('wlan0', {}).get('address', '')
    storage.require(re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', observed_mac) and
                    seeds['expected_mac'] == observed_mac.encode() + b'\n',
                    'Wi-Fi radio input belongs to a different printer')
    country = seeds['country'].strip()
    storage.require(re.fullmatch(rb'00|[A-Z]{2}', country), 'Invalid qualified Wi-Fi country')
    seeds.update(connection_profile(country))
    return seeds


def staging_parent(path):
    # Provisioned navigation ancestors may be traversable. The platform
    # directory, Wi-Fi files and transaction directories remain private.
    info = path.lstat()
    storage.require(not any(parent.is_symlink() for parent in path.parents) and
                    stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and
                    stat.S_IMODE(info.st_mode) in (0o700, 0o711, 0o755),
                    'Developer staging ancestor must be owned and protected')


def staged_profile(udisk):
    return udisk / '.k2-unlocked/system/platform/wifi/staged'


def publish_staged_profile(udisk, seeds):
    publish_wifi_bundle(udisk, staged_profile(udisk), seeds)


def staged_radio(udisk):
    return staged_profile(udisk).with_name('radio.staged')


def ensure_staging_parent(path, mode):
    try:
        path.mkdir(mode=mode)
    except FileExistsError:
        staging_parent(path)
        return
    staging_parent(path)
    path.chmod(mode)


def publish_wifi_bundle(udisk, target, seeds):
    for path in reversed(target.parents):
        if path == udisk or not path.is_relative_to(udisk):
            continue
        mode = 0o700 if path == target.parent else 0o755
        if path == udisk / '.k2-unlocked':
            mode = 0o711
        ensure_staging_parent(path, mode)
    storage.require(not os.path.lexists(target), 'A Developer Boot Wi-Fi profile is already staged')
    pending = Path(tempfile.mkdtemp(prefix='.staged-', dir=target.parent))
    try:
        for name, data in seeds.items():
            fd = os.open(pending / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        storage.sync_directory(pending)
        pending.rename(target)
        storage.sync_directory(target.parent)
    finally:
        if pending.exists():
            shutil.rmtree(pending)


def fingerprints(seeds):
    return {name: hashlib.sha256(data).hexdigest() for name, data in seeds.items()}


def clean_staged_profile(udisk, expected):
    target = staged_profile(udisk)
    if not os.path.lexists(target):
        return
    staging_parent(target)
    transaction.state_directory(target)
    children = list(target.iterdir())
    storage.require(set(path.name for path in children) == expected.keys(),
                    'Staged Wi-Fi profile contents changed')
    for path in children:
        info = path.lstat()
        storage.require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                        and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600
                        and info.st_size <= 4 * 1024 * 1024
                        and hashlib.sha256(path.read_bytes()).hexdigest() == expected[path.name],
                        'Staged Wi-Fi profile changed')
    for path in children:
        path.unlink()
    target.rmdir()
    storage.sync_directory(target.parent)

def provision(backing, seeds):
    parent = backing
    for name in ('system', 'platform'):
        parent = parent / name
        parent.mkdir(mode=0o700, exist_ok=True)
        if name == 'system':
            staging_parent(parent)
        else:
            transaction.state_directory(parent)
    target = parent / 'wifi'
    # Update only the test-owned settings. Atomic generation replacement is
    # unnecessary when the current profile already matches.
    if os.path.lexists(target):
        transaction.state_directory(target)
        storage.require(set(p.name for p in target.iterdir()) == seeds.keys() and
                        all((target / name).is_file() and not (target / name).is_symlink() and
                            (target / name).read_bytes() == data for name, data in seeds.items()),
                        'Existing developer Wi-Fi profile differs. Move it aside before retrying.')
        return
    pending = Path(tempfile.mkdtemp(prefix='.wifi-', dir=parent))
    try:
        for name, data in seeds.items():
            fd = os.open(pending / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        storage.sync_directory(pending)
        pending.rename(target)
        storage.sync_directory(parent)
    finally:
        if pending.exists():
            shutil.rmtree(pending)
