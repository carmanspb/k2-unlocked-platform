#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Prepare a private K2 Plus wireless diagnostic bundle; never installs anything."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct

FIRMWARE = 'brcmfmac43456-sdio.bin'
NVRAM = 'brcmfmac43456-sdio.txt'
IDENTITY = 'identity.json'
NODE = '/soc/mmc@4021000/wifi@1'
TEMPLATE_MAC = '00:90:4c:c5:12:38'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_regular(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError('Invalid wireless input size or type')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            data = stream.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError('Wireless input changed while reading')
        return data
    finally:
        os.close(fd)


def mac_bytes(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', value):
        raise ValueError('Expected a canonical observed stock MAC')
    data = bytes.fromhex(value.replace(':', ''))
    if data == bytes(6) or data[0] & 1:
        raise ValueError('Stock MAC must be nonzero and unicast')
    return data


def validate(firmware, nvram, identity):
    if not isinstance(identity, dict) or set(identity) != {'model', 'source', 'mac'}:
        raise ValueError('Unexpected identity fields')
    if identity['model'] != 'k2-plus' or identity['source'] != 'observed-stock-wlan0':
        raise ValueError('Expected same-printer K2 Plus stock identity')
    mac_bytes(identity['mac'])
    if not 32 <= len(firmware) <= 2 * 1024 * 1024 or b'FWID' not in firmware or b'4345' not in firmware:
        raise ValueError('Expected an installed 4345-family firmware candidate')
    if not 1 <= len(nvram) <= 64 * 1024 or any(c not in (9, 10, 13) and not 32 <= c <= 126 for c in nvram):
        raise ValueError('Invalid NVRAM text')
    fields = {}
    for line in nvram.decode('ascii').splitlines():
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        match = re.fullmatch(r'([A-Za-z0-9_/]+)\s*=\s*(.*)', line)
        if not match or match[1] in fields:
            raise ValueError('Invalid or duplicate NVRAM key')
        key, value = match.groups()
        if re.search(r'(^|_)(ssid|psk|passwd|password|token|secret|serial|uuid|account|email)(_|$)', key, re.I):
            raise ValueError('NVRAM contains an unexpected identity or credential field')
        fields[key] = value
    if not all(fields.get(k) for k in ('boardrev', 'boardtype', 'ccode', 'regrev')):
        raise ValueError('NVRAM requires board and regulatory settings')
    if fields.get('macaddr', '').lower() not in (TEMPLATE_MAC, identity['mac']):
        raise ValueError('NVRAM MAC belongs to neither the template nor this printer')


def create(args):
    for path in (args.nvram, args.identity):
        if path.stat().st_mode & 0o077:
            raise ValueError('NVRAM and identity inputs must be private')
    firmware = read_regular(args.firmware, 2 * 1024 * 1024)
    nvram = read_regular(args.nvram, 64 * 1024)
    identity = json.loads(read_regular(args.identity, 4096))
    validate(firmware, nvram, identity)
    identity_data = (json.dumps(identity, sort_keys=True) + '\n').encode()
    files = {FIRMWARE: firmware, NVRAM: nvram, IDENTITY: identity_data}
    manifest = {'schema': 1, 'scope': 'private-same-printer-diagnostic-only',
                'contains_printer_identity': True,
                'files': {name: digest(data) for name, data in files.items()}}
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, data in dict(files, **{'manifest.json': (json.dumps(manifest, indent=2) + '\n').encode()}).items():
        fd = os.open(args.output / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
    print('Prepared private same-printer wireless inputs; nothing installed.')


def load(folder, model='k2-plus'):
    if model != 'k2-plus' or folder.is_symlink() or not folder.is_dir() or folder.stat().st_mode & 0o077:
        raise ValueError('Wireless bundle requires a private K2 Plus directory')
    names = {FIRMWARE, NVRAM, IDENTITY, 'manifest.json'}
    if {p.name for p in folder.iterdir()} != names:
        raise ValueError('Unexpected wireless bundle files')
    for name in names:
        if (folder / name).stat().st_mode & 0o077:
            raise ValueError('Wireless bundle files must be private')
    raw = read_regular(folder / 'manifest.json', 4096)
    manifest = json.loads(raw)
    if (not isinstance(manifest, dict) or set(manifest) != {'schema', 'scope', 'contains_printer_identity', 'files'} or
            manifest['schema'] != 1 or manifest['scope'] != 'private-same-printer-diagnostic-only' or
            manifest['contains_printer_identity'] is not True or not isinstance(manifest['files'], dict) or
            set(manifest['files']) != names - {'manifest.json'}):
        raise ValueError('Invalid wireless bundle manifest')
    files = {name: read_regular(folder / name, limit) for name, limit in
             [(FIRMWARE, 2 * 1024 * 1024), (NVRAM, 64 * 1024), (IDENTITY, 4096)]}
    if any(digest(data) != manifest['files'][name] for name, data in files.items()):
        raise ValueError('Wireless bundle checksum mismatch')
    identity = json.loads(files[IDENTITY])
    validate(files[FIRMWARE], files[NVRAM], identity)
    return {'firmware': files[FIRMWARE], 'nvram': files[NVRAM], 'mac': identity['mac'],
            'manifest_sha256': digest(raw)}


def read_property(data, position, strings_start, strings, stack, properties):
    if not stack or position + 8 > strings_start:
        raise ValueError('Invalid tree property')
    length, index = struct.unpack_from('>II', data, position)
    position += 8
    end = strings.find(b'\0', index)
    if index >= len(strings) or end < 0 or position + length > strings_start:
        raise ValueError('Invalid property bounds')
    name = strings[index:end].decode('ascii')
    key = ('/'.join(stack) or '/', name)
    if not name or key in properties:
        raise ValueError('Duplicate or empty property')
    properties[key] = data[position:position + length]
    position = (position + length + 3) & ~3
    return position


def read_tree_nodes(data, h, start, strings_start):
    strings = data[strings_start:]
    stack, properties, leaves, children, seen = [], {}, {}, set(), set()
    position = start
    while position + 4 <= strings_start:
        tag = position
        token = struct.unpack_from('>I', data, position)[0]
        position += 4
        if token == 1:
            end = data.find(b'\0', position, strings_start)
            if end < 0:
                raise ValueError('Unterminated node name')
            name = data[position:end].decode('ascii')
            if '/' in name or (not stack and name) or (stack and not name):
                raise ValueError('Invalid node name')
            if stack:
                children.add('/'.join(stack) or '/')
            stack.append(name)
            path = '/'.join(stack) or '/'
            if path in seen:
                raise ValueError('Duplicate node')
            seen.add(path)
            position = (end + 4) & ~3
        elif token == 2:
            if not stack:
                raise ValueError('Unbalanced node')
            path = '/'.join(stack) or '/'
            if path not in children:
                leaves[path] = tag
            stack.pop()
        elif token == 3:
            position = read_property(data, position, strings_start, strings, stack, properties)
        elif token == 9:
            if stack or position != strings_start or '/' not in seen:
                raise ValueError('Invalid tree ending')
            return h, properties, leaves
        elif token != 4:
            raise ValueError('Unknown tree token')
    raise ValueError('Missing tree end')


def tree_properties(data):
    """Read canonical v17 trees; return properties and leaf-node end offsets."""
    if len(data) < 40:
        raise ValueError('Truncated wireless tree')
    h = list(struct.unpack_from('>10I', data))
    magic, total, start, strings_start, reserve, version, compatible, _, strings_size, structure_size = h
    if (magic != 0xd00dfeed or total != len(data) or version != 17 or compatible not in (16, 17) or
            not 40 <= reserve < start or start % 4 or reserve % 8 or
            strings_start != start + structure_size or strings_start + strings_size != total):
        raise ValueError('Expected a canonical bounded wireless tree')
    position = reserve
    while position + 16 <= start:
        address, size = struct.unpack_from('>QQ', data, position)
        position += 16
        if not address and not size:
            break
    else:
        raise ValueError('Unterminated reservation map')
    return read_tree_nodes(data, h, start, strings_start)


def preserve_mac(data, value):
    """Supply only the observed stock MAC to the existing Wi-Fi function node."""
    mac = mac_bytes(value)
    header, before, leaves = tree_properties(data)
    compatible = before.get((NODE, 'compatible'), b'')
    if (NODE not in leaves or before.get((NODE, 'reg')) != struct.pack('>I', 1) or
            not compatible.endswith(b'\0') or
            not {b'brcm,bcm43456-fmac', b'brcm,bcm4329-fmac'} <= set(compatible.split(b'\0'))):
        raise ValueError('Missing expected K2 Plus wireless function')
    for name in ('mac-address', 'address'):
        if (NODE, name) in before and before[NODE, name] != mac:
            raise ValueError('Conflicting higher-priority wireless identity property')
    key = (NODE, 'local-mac-address')
    if key in before:
        if before[key] != mac:
            raise ValueError('Existing wireless MAC differs from observed stock identity')
        return data
    start, strings_start = header[2:4]
    strings = data[strings_start:]
    index = strings.find(b'local-mac-address\0')
    if index < 0:
        index = len(strings)
        strings += b'local-mac-address\0'
    prop = struct.pack('>III', 3, 6, index) + mac + bytes(2)
    at = leaves[NODE]
    structure = data[start:at] + prop + data[at:strings_start]
    result = bytearray(data[:start] + structure + strings)
    header[1], header[3], header[8], header[9] = len(result), start + len(structure), len(strings), len(structure)
    struct.pack_into('>10I', result, 0, *header)
    _, after, _ = tree_properties(result)
    if after != before | {key: mac}:
        raise ValueError('Unexpected wireless tree change')
    return bytes(result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('firmware', 'nvram', 'identity', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    try:
        create(parser.parse_args())
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(1, f'Wireless preparation failed: {error}\n')
