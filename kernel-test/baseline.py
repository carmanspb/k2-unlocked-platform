"""Allowlisted, read-only stock inventory. Never read account/network configuration."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import struct
import sys


class Stock:
    def read(self, path, limit=4096, binary=False):
        with open(path, 'rb') as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError('Inventory attribute exceeds its bound')
        return data if binary else data.decode('utf-8', errors='strict').strip('\0\n ')

    def command(self, args):
        result = subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=10, env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C'})
        if len(result.stdout) > 4096:
            raise ValueError('Inventory command exceeds its bound')
        return result.stdout.decode().strip()

    def paths(self, pattern):
        return sorted(Path('/').glob(pattern.lstrip('/')))

    def sha256(self, path):
        digest = hashlib.sha256()
        with open(path, 'rb') as stream:
            remaining = 16 * 1024 * 1024
            while remaining:
                data = stream.read(min(remaining, 128 * 1024))
                if not data:
                    raise ValueError('Truncated kernel partition')
                digest.update(data)
                remaining -= len(data)
            if stream.read(1):
                raise ValueError('Unexpected kernel partition size')
        return digest.hexdigest()


def capture(stock=None):
    stock = stock or Stock()
    result = {'schema': 1, 'runtime': {'python_version': list(sys.version_info[:3]),
              'pointer_bytes': struct.calcsize('P'), 'implementation': sys.implementation.name}, 'captured_at_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
              'errors': [], 'privacy': 'Contains machine serial and MAC addresses. No account credentials or Wi-Fi configuration collected.'}

    def field(name, operation):
        try:
            result[name] = operation()
        except (OSError, ValueError, UnicodeError, StopIteration, subprocess.SubprocessError):
            result['errors'].append(name)
            result[name] = None

    field('model', lambda: stock.read('/proc/device-tree/model'))
    field('compatible', lambda: stock.read('/proc/device-tree/compatible', binary=True).rstrip(b'\0').decode().split('\0'))
    field('kernel', lambda: stock.read('/proc/sys/kernel/osrelease'))
    field('boot_id', lambda: stock.read('/proc/sys/kernel/random/boot_id'))
    field('cpu_online', lambda: stock.read('/sys/devices/system/cpu/online'))
    field('clocksource', lambda: stock.read('/sys/devices/system/clocksource/clocksource0/current_clocksource'))
    # Select one value from cmdline; never retain the complete kernel command line.
    field('root', lambda: next(value[5:] for value in stock.read('/proc/cmdline').split() if value.startswith('root=')))
    field('serial_number', lambda: stock.command(['/usr/bin/get_sn_mac.sh', 'sn']))
    if result['serial_number'] is not None and not re.fullmatch('[0-9A-Fa-f]{14}', result['serial_number']):
        result['serial_number'] = None
        result['errors'].append('serial_number')
    result['network'] = {}
    for entry in stock.paths('/sys/class/net/*'):
        name = entry.name
        if name == 'lo':
            continue
        values = {}
        for key in ('address', 'operstate'):
            try:
                values[key] = stock.read(str(entry / key), 128)
            except (OSError, ValueError, UnicodeError):
                result['errors'].append('network.' + name + '.' + key)
        result['network'][name] = values
    result['boot_settings'] = {}
    for name in ('bootcmd', 'boot_normal', 'boot_partition', 'root_partition', 'boot_fastboot'):
        try:
            result['boot_settings'][name] = stock.command(['fw_printenv', '-n', name])
        except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
            result['errors'].append('boot_settings.' + name)
    result['partitions'] = {}
    for entry in stock.paths('/sys/class/block/mmcblk0p*'):
        values = {}
        for key in ('partition', 'size', 'ro'):
            try:
                values[key] = stock.read(str(entry / key), 128)
            except (OSError, ValueError, UnicodeError):
                result['errors'].append('partitions.' + entry.name + '.' + key)
        result['partitions'][entry.name] = values
    result['kernel_sha256'] = {}
    for name in ('bootA', 'bootB'):
        try:
            result['kernel_sha256'][name] = stock.sha256('/dev/by-name/' + name)
        except (OSError, ValueError):
            result['errors'].append('kernel_sha256.' + name)
    result['bound_devices'] = {}
    for bus in ('platform', 'sdio', 'usb', 'mdio_bus', 'i2c', 'spi'):
        pairs = []
        for driver in stock.paths('/sys/bus/' + bus + '/drivers/*'):
            for entry in driver.iterdir():
                if entry.is_symlink() and entry.is_dir() and entry.name != 'module':
                    pairs.append([driver.name, entry.name])
        result['bound_devices'][bus] = sorted(pairs)
    return result


def save(path, value):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'w') as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())


def compare(before, after):
    # Time, boot ID and network link state can change without changing hardware.
    checks = ('runtime', 'model', 'compatible', 'serial_number', 'kernel', 'root', 'cpu_online',
              'clocksource', 'boot_settings', 'partitions', 'kernel_sha256', 'bound_devices')
    changed = [name for name in checks if before.get(name) != after.get(name)]
    addresses = lambda sample: {name: fields.get('address') for name, fields in sample.get('network', {}).items()}
    if addresses(before) != addresses(after):
        changed.append('network_addresses')
    errors = sorted(set(before.get('errors', []) + after.get('errors', [])))
    return {'status': 'inconclusive' if errors else 'failed' if changed else 'passed',
            'changed_fields': changed, 'unavailable_fields': errors,
            'scope': 'Stock inventory repeatability only; kernel trial and recovery were not tested.'}


def tree_fingerprint(data):
    """Hash all parsed FDT properties/reservations, excluding layout and unused memory."""
    if not 40 <= len(data) <= 2 * 1024 * 1024:
        raise ValueError('Stock device tree size is invalid')
    magic, total, start, strings, reserve, version, compatible, cpu, string_size, structure_size = struct.unpack_from('>10I', data)
    end, strings_end = start + structure_size, strings + string_size
    if (magic != 0xd00dfeed or total != len(data) or version != 17 or compatible not in (16, 17)
            or not 40 <= reserve < start or reserve % 8 or start % 4
            or not start < end <= strings <= strings_end <= total):
        raise ValueError('Stock device tree layout is invalid')
    reservations = []
    position = reserve
    while position + 16 <= start:
        address, size = struct.unpack_from('>QQ', data, position)
        position += 16
        if not address and not size:
            break
        reservations.append([address, size])
    else:
        raise ValueError('Unterminated stock memory reservations')
    stack, nodes, properties, ended = [], set(), {}, False
    position = start
    while position + 4 <= end:
        token = struct.unpack_from('>I', data, position)[0]
        position += 4
        if token == 1:
            stop = data.find(b'\0', position, end)
            if stop < 0 or len(stack) >= 64:
                raise ValueError('Invalid stock device-tree node')
            name = data[position:stop].decode('ascii')
            if '/' in name or (not stack and (name or nodes)) or (stack and not name):
                raise ValueError('Invalid stock device-tree path')
            stack.append(name)
            path = '/'.join(stack) or '/'
            if path in nodes:
                raise ValueError('Duplicate stock device-tree node')
            nodes.add(path)
            position = (stop + 4) & ~3
        elif token == 2:
            if not stack:
                raise ValueError('Unbalanced stock device tree')
            stack.pop()
        elif token == 3:
            if not stack or position + 8 > end:
                raise ValueError('Invalid stock device-tree property')
            length, index = struct.unpack_from('>II', data, position)
            position += 8
            stop = data.find(b'\0', strings + index, strings_end)
            if index >= string_size or stop < 0 or position + length > end:
                raise ValueError('Stock property exceeds its block')
            name = data[strings + index:stop].decode('ascii')
            key = ('/'.join(stack) or '/', name)
            if not name or key in properties:
                raise ValueError('Duplicate or empty stock property')
            properties[key] = data[position:position + length].hex()
            position = (position + length + 3) & ~3
        elif token == 9:
            if stack or not nodes or any(data[position:end]):
                raise ValueError('Invalid stock device-tree terminator')
            ended = True
            break
        elif token != 4:
            raise ValueError('Invalid stock device-tree token')
    if not ended:
        raise ValueError('Incomplete stock device tree')
    canonical = {'boot_cpu': cpu, 'reservations': reservations, 'nodes': sorted(nodes),
                 'properties': [[path, name, value] for (path, name), value in sorted(properties.items())]}
    digest = hashlib.sha256(json.dumps(canonical, separators=(',', ':'), sort_keys=True).encode()).hexdigest()
    return {'schema': 1, 'sha256': digest, 'nodes': len(nodes), 'properties': len(properties)}
