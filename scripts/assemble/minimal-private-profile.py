#!/usr/bin/env python3
"""Prepare private Wi-Fi/SSH inputs outside Git; never contacts a printer."""
import argparse
import getpass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('private_wireless', ROOT / 'tools/kernel-test/host/wireless-diagnostic.py')
wireless = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wireless)
NAMES = {'network-profile', 'country', 'expected_mac', 'wpa_supplicant.conf',
         'ssh_password_hash', 'ssh_host_ed25519_key', wireless.FIRMWARE, wireless.NVRAM}
RADIO_NAMES = {'radio-country.get', 'radio-country.expected'}


def radio_country_files(observed):
    request = struct.pack('<5I', 262, 12, 20, 0, 0) + b'country\0'
    country = observed['country'].encode().ljust(4, b'\0')
    ccode = observed['ccode'].encode().ljust(4, b'\0')
    payload = country + struct.pack('<I', observed['revision']) + ccode
    # Fixed brcmfmac vendor ABI: DATA attribute followed by LEN, padded to 4 bytes.
    expected = struct.pack('<2H', 16, 2) + payload + struct.pack('<3H', 6, 1, 12) + b'\0\0'
    return {'radio-country.get': request, 'radio-country.expected': expected}


def require(value, message):
    if not value:
        raise ValueError(message)


def private_output(path):
    path = Path(path).absolute()
    require(not path.is_symlink() and not any(p.is_symlink() for p in path.parents), 'Private output cannot use symlink parents')
    # An empty mount-point placeholder is not Git metadata. Files (including
    # worktree gitdir pointers), links and populated metadata remain excluded.
    def git_metadata(parent):
        marker = parent / '.git'
        return marker.is_symlink() or marker.is_file() or (marker.is_dir() and any(marker.iterdir()))
    require(not path.resolve().is_relative_to(ROOT) and not any(git_metadata(p) for p in (path, *path.parents)),
            'Private credentials and images must remain outside Git checkouts')
    return path


def private_read(path, limit):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and
            stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1, 'Private input must be an owned 0600 regular file')
    return wireless.read_regular(path, limit)


def password_hash(password):
    require(isinstance(password, str) and 8 <= len(password.encode()) <= 128 and
            not any(char in password for char in '\x00\r\n'), 'Provide an SSH password of 8 to 128 UTF-8 bytes')
    result = subprocess.run(['openssl', 'passwd', '-6', '-stdin'], input=password.encode() + b'\n',
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=10).stdout
    require(valid_password_hash(result), 'Invalid generated SSH password hash')
    return result


def valid_password_hash(data):
    return re.fullmatch(rb'\$6\$[./A-Za-z0-9]{1,16}\$[./A-Za-z0-9]{86}\n', data) is not None


def encoded_wpa(country, ssid_hex, psk):
    return ('country=' + country + '\nctrl_interface=DIR=/run/private/wpa GROUP=0\nupdate_config=0\n'
            'network={\n    ssid=' + ssid_hex + '\n    psk=' + psk +
            '\n    key_mgmt=WPA-PSK\n    scan_ssid=1\n}\n').encode()


def wpa_configuration(country, ssid, passphrase):
    require(isinstance(country, str) and re.fullmatch('00|[A-Z]{2}', country) and country not in ('XX', 'ZZ'),
            'Provide the observed global regulatory domain')
    require(isinstance(ssid, str) and 1 <= len(ssid.encode('utf-8')) <= 32, 'SSID must contain 1 to 32 UTF-8 bytes')
    secret = passphrase.encode('utf-8')
    if re.fullmatch('[0-9a-fA-F]{64}', passphrase):
        psk = passphrase.lower()
    else:
        require(8 <= len(secret) <= 63, 'WPA2 passphrase must contain 8 to 63 UTF-8 bytes or be a 64-digit PSK')
        psk = hashlib.pbkdf2_hmac('sha1', secret, ssid.encode('utf-8'), 4096, 32).hex()
    return encoded_wpa(country, ssid.encode('utf-8').hex(), psk)


def checked_stock_regulatory(value):
    require(isinstance(value, dict) and set(value) == {'country', 'ccode', 'revision', 'source', 'global_country'} and
            value.get('source') in ('stock-wl-country', 'stock-iw-global') and
            isinstance(value.get('country'), str) and re.fullmatch('[A-Z]{2}', value['country']) is not None and
            value['country'] not in ('XX', 'ZZ'), 'Invalid stock regulatory observation')
    require(isinstance(value['global_country'], str) and re.fullmatch('00|[A-Z]{2}', value['global_country']) and
            value['global_country'] not in ('XX', 'ZZ'), 'Invalid stock global domain')
    if value['source'] == 'stock-wl-country':
        require(isinstance(value.get('ccode'), str) and re.fullmatch('[A-Z0-9]{2,3}', value['ccode']) is not None and
                type(value.get('revision')) is int and 0 <= value['revision'] <= 65535,
                'Invalid active firmware country mapping')
    else:
        require(value['ccode'] is None and value['revision'] is None, 'Unexpected global country mapping')
    return dict(value)


def country_from_baseline(path, wireless_folder):
    value = json.loads(private_read(Path(path), 256 * 1024))
    require(isinstance(value, dict) and value.get('schema') == 2 and value.get('errors') == [],
            'Use a complete stock baseline')
    radio = wireless.load(Path(wireless_folder))
    network = value.get('network')
    require(isinstance(network, dict) and isinstance(network.get('wlan0'), dict) and
            network['wlan0'].get('address') == radio['mac'],
            'Country baseline belongs to a different radio')
    observed = value.get('wifi_regulatory')
    require(isinstance(observed, dict) and isinstance(observed.get('kernel'), dict),
            'Missing stock regulatory observations')
    selected = observed.get('selected')
    require(observed.get('status') == 'resolved', 'Stock country is unavailable or conflicting')
    global_country = observed['kernel'].get('global_country')
    require(isinstance(selected, dict), 'Missing active stock country')
    selected = checked_stock_regulatory(dict(selected, global_country=global_country))
    if isinstance(global_country, str) and re.fullmatch('[A-Z]{2}', global_country):
        require(global_country == selected['country'], 'Stock regulatory observations conflict')
    if selected['source'] == 'stock-wl-country':
        require(observed.get('firmware') == {key: selected[key] for key in ('country', 'ccode', 'revision')},
                'Selected country differs from the firmware observation')
    else:
        require(observed.get('kernel', {}).get('global_country') == selected['country'],
                'Selected country differs from the kernel observation')
    return selected


def create(country, ssid, passphrase, ssh_password, host_key, wireless_folder, output, stock_regulatory=None):
    output = private_output(output)
    config = wpa_configuration(country, ssid, passphrase)
    hashed = password_hash(ssh_password)
    host = private_read(Path(host_key), 4096)
    require(host.startswith(struct.pack('>I', 11) + b'ssh-ed25519') and len(host) >= 79,
            'Use a Dropbear-format Ed25519 server host key')
    radio = wireless.load(Path(wireless_folder))
    nvram = radio['nvram'].decode('ascii')
    lines = [line for line in nvram.splitlines() if not re.match(r'\s*macaddr\s*=', line)]
    if stock_regulatory is not None:
        stock_regulatory = checked_stock_regulatory(stock_regulatory)
        require(stock_regulatory['global_country'] == country, 'Global domain differs from the stock baseline')
        if stock_regulatory.get('source') == 'stock-wl-country':
            require(re.fullmatch('[A-Z0-9]{2,3}', stock_regulatory.get('ccode', '')) is not None and
                    type(stock_regulatory.get('revision')) is int and 0 <= stock_regulatory['revision'] <= 65535,
                    'Invalid firmware country mapping')
            lines = [line for line in lines if not re.match(r'\s*(ccode|regrev)\s*=', line)]
            lines += ['ccode=' + stock_regulatory['ccode'], 'regrev=' + str(stock_regulatory['revision'])]
    nvram = ('\n'.join(lines) + '\nmacaddr=' + radio['mac'] + '\n').encode()
    identity = {'model': 'k2-plus', 'source': 'observed-stock-wlan0', 'mac': radio['mac']}
    wireless.validate(radio['firmware'], nvram, identity)
    files = {'network-profile': b'k2-minimal-private-v2\n', 'country': (country + '\n').encode(),
             'expected_mac': (radio['mac'] + '\n').encode(), 'wpa_supplicant.conf': config,
             'ssh_password_hash': hashed, 'ssh_host_ed25519_key': host,
             wireless.FIRMWARE: radio['firmware'], wireless.NVRAM: nvram}
    if stock_regulatory is not None and stock_regulatory['source'] == 'stock-wl-country':
        files.update(radio_country_files(stock_regulatory))
    manifest = {'schema': 1, 'profile': 'k2-minimal-private-v2', 'contains_printer_identity': True,
                'contains_credentials': True, 'distributable': False,
                'files': {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}}
    if stock_regulatory is not None:
        manifest['stock_regulatory'] = stock_regulatory
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    for name, data in dict(files, **{'manifest.json': (json.dumps(manifest, sort_keys=True, indent=2) + '\n').encode()}).items():
        fd = os.open(output / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
    return manifest


def load(folder):
    folder = private_output(folder)
    info = folder.lstat()
    require(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700 and info.st_uid == os.geteuid(),
            'Private profile directory must be owned and 0700')
    require(not folder.is_symlink() and not any(p.is_symlink() for p in folder.absolute().parents), 'Unsafe private profile path')
    manifest = json.loads(private_read(folder / 'manifest.json', 8192))
    require(isinstance(manifest, dict), 'Invalid private profile manifest')
    observed = checked_stock_regulatory(manifest['stock_regulatory']) if 'stock_regulatory' in manifest else None
    names = NAMES | (RADIO_NAMES if observed is not None and observed['source'] == 'stock-wl-country' else set())
    require({p.name for p in folder.iterdir()} == names | {'manifest.json'}, 'Unexpected private profile files')
    require(manifest.get('schema') == 1 and manifest.get('profile') == 'k2-minimal-private-v2' and
            manifest.get('contains_printer_identity') is True and manifest.get('contains_credentials') is True and
            manifest.get('distributable') is False and set(manifest.get('files', {})) == names, 'Invalid private profile manifest')
    limits = {wireless.FIRMWARE: 2 * 1024 * 1024, wireless.NVRAM: 64 * 1024}
    files = {name: private_read(folder / name, limits.get(name, 8192)) for name in names}
    require(all(hashlib.sha256(data).hexdigest() == manifest['files'][name] for name, data in files.items()),
            'Private profile checksum mismatch')
    require(files['network-profile'] == b'k2-minimal-private-v2\n', 'Unknown private network profile')
    country = files['country'].decode('ascii').strip()
    require(re.fullmatch('00|[A-Z]{2}', country) and country not in ('XX', 'ZZ'), 'Invalid private global domain')
    config = files['wpa_supplicant.conf'].decode('ascii')
    ssid = re.findall(r'^    ssid=([0-9a-f]+)$', config, re.M)
    psk = re.findall(r'^    psk=([0-9a-f]{64})$', config, re.M)
    require(len(ssid) == len(psk) == 1 and 2 <= len(ssid[0]) <= 64 and len(ssid[0]) % 2 == 0 and
            files['wpa_supplicant.conf'] == encoded_wpa(country, ssid[0], psk[0]), 'Noncanonical private network configuration')
    require(valid_password_hash(files['ssh_password_hash']), 'Invalid private SSH password hash')
    require(files['ssh_host_ed25519_key'].startswith(struct.pack('>I', 11) + b'ssh-ed25519') and
            len(files['ssh_host_ed25519_key']) >= 79, 'Invalid private host-key format')
    mac = files['expected_mac'].decode('ascii').strip()
    wireless.validate(files[wireless.FIRMWARE], files[wireless.NVRAM],
                      {'model': 'k2-plus', 'source': 'observed-stock-wlan0', 'mac': mac})
    require(('\nmacaddr=' + mac + '\n').encode() in files[wireless.NVRAM], 'Private NVRAM must preserve the observed MAC')
    if 'stock_regulatory' in manifest:
        observed = checked_stock_regulatory(manifest['stock_regulatory'])
        require(observed['global_country'] == country, 'Profile global domain differs from the stock observation')
        if observed['source'] == 'stock-wl-country':
            nvram = files[wireless.NVRAM].decode('ascii')
            require(re.findall(r'^ccode=(.*)$', nvram, re.M) == [observed['ccode']] and
                    re.findall(r'^regrev=(.*)$', nvram, re.M) == [str(observed['revision'])],
                    'Profile NVRAM differs from the active stock country mapping')
            require(all(files[name] == data for name, data in radio_country_files(observed).items()),
                    'Radio getter or expected reply differs from stock mapping')
    return files


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True, help='Private stock baseline; country is reused automatically')
    for name in ('host-key', 'wireless', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    try:
        require(sys.stdin.isatty(), 'Use an interactive terminal for private inputs')
        regulatory = country_from_baseline(args.baseline, args.wireless)
        ssid = getpass.getpass('Wi-Fi SSID (not echoed): ')
        secret = getpass.getpass('Wi-Fi passphrase or PSK (not echoed): ')
        ssh_password = getpass.getpass('SSH login password (not echoed): ')
        create(regulatory['global_country'], ssid, secret, ssh_password, args.host_key, args.wireless, args.output,
               stock_regulatory=regulatory)
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        parser.exit(1, 'Private profile preparation failed; check input formats, permissions and paths. No secrets were printed.\n')
    print('Prepared a private, non-distributable profile. No printer was contacted.')
