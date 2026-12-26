# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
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


MINIMUM_STOCK_VERSION = {'k2-plus': (1, 1, 5, 5), 'k2-pro': (1, 1, 8, 3)}


def require_stock_version(model, version):
    """Check the host firmware only. Attached peripherals can have different versions."""
    if not isinstance(version, str) or not re.fullmatch(r'V?[0-9]{1,4}(?:\.[0-9]{1,4}){2,3}', version):
        raise ValueError('Cannot determine the stock Creality firmware version')
    parts = tuple(map(int, version.lstrip('V').split('.')))
    normalized = parts + (0,) if len(parts) == 3 else parts
    minimum = MINIMUM_STOCK_VERSION[model]
    if normalized < minimum:
        needed = '.'.join(map(str, minimum))
        printer = {'k2-plus': 'K2 Plus', 'k2-pro': 'K2 Pro'}[model]
        raise ValueError(f'{printer} has stock Creality firmware version {version}. '
                         f'The compatibility trial and installation require {needed} or later. '
                         'Update stock firmware for this model and run the compatibility check again.')


PLUS_PANELS = frozenset({
    'gc9503cv_ue_480_800',
    'st7701_9bit_spi_tjc_480_800',
    'st7701_9bit_spi_tjc_lc_480_800',
    'st7701_9bit_spi_tjc_lc6_480_800',
    'st7701_9bit_spi_dc_480_800',
})


def panel_model(command):
    """Mirror the shared ARM selector, rejecting unrecognized explicit IDs."""
    panels = [arg[7:] for arg in command if arg.startswith('lcm_id=')]
    if not panels:
        return 'k2-plus'
    if len(panels) == 1:
        if panels[0] in PLUS_PANELS:
            return 'k2-plus'
        if panels[0] in ('st7701_9bit_mipi_tjc_480_800', 'nv3049_mipi_tjc39_480_800'):
            return 'k2-pro'
    raise ValueError('Unsupported or ambiguous stock panel selector')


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

    def reported_versions(self):
        return local_mcu_versions()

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


def read_kernel_regulatory(stock):
    kernel = {'global_country': None, 'phys': []}
    section = None
    for line in stock.command(['iw', 'reg', 'get']).splitlines():
        if line == 'global':
            section = 'global'
        elif re.fullmatch(r'phy#[0-9]+(?: \(self-managed\))?', line):
            section = 'phy'
        else:
            match = re.fullmatch(r'\s*country ([A-Z0-9]{2}):[^\n]*', line)
            if match and section == 'global':
                if kernel['global_country'] is not None:
                    raise ValueError('Duplicate global domain')
                kernel['global_country'] = match[1]
            elif match and section == 'phy':
                kernel['phys'].append(match[1])
    if len(kernel['phys']) > 16:
        raise ValueError('Too many PHY domains')
    return kernel


def wifi_regulatory(stock):
    """Read active domains only; no scans, configuration files or credentials."""
    kernel = {'global_country': None, 'phys': []}
    firmware = None
    try:
        kernel = read_kernel_regulatory(stock)
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        kernel = {'global_country': None, 'phys': []}
    try:
        value = stock.command(['wl', '-i', 'wlan0', 'country'])
        match = re.fullmatch(r"([A-Z]{2}) \(([A-Z0-9]{2,3})/([0-9]{1,5})\)(?:[ \t]+[A-Za-z][A-Za-z ,.&()'/-]{0,95})?", value)
        if match and match[1] not in ('XX', 'ZZ') and int(match[3]) <= 65535:
            firmware = {'country': match[1], 'ccode': match[2], 'revision': int(match[3])}
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        pass
    global_country = kernel['global_country']
    concrete = bool(global_country and re.fullmatch('[A-Z]{2}', global_country) and
                    global_country not in ('XX', 'ZZ'))
    selected = None
    status = 'unavailable'
    if firmware and concrete and firmware['country'] != global_country:
        status = 'conflicting'
    elif firmware:
        selected = dict(firmware, source='stock-wl-country')
    elif concrete:
        selected = {'country': global_country, 'ccode': None, 'revision': None,
                    'source': 'stock-iw-global'}
    if selected:
        status = 'resolved'
    return {'status': status, 'kernel': kernel, 'firmware': firmware, 'selected': selected}


def partition_inventory(stock):
    """Read the slot labels and geometry from sysfs."""
    partitions, errors = {}, []
    for entry in stock.paths('/sys/class/block/mmcblk0p*'):
        values = {}
        for key in ('partition', 'start', 'size', 'ro', 'dev'):
            try:
                values[key] = stock.read(str(entry / key), 128)
            except (OSError, ValueError, UnicodeError):
                errors.append('partitions.' + entry.name + '.' + key)
        try:
            event = stock.read(str(entry / 'uevent'), 4096)
            labels = [row.split('=', 1)[1] for row in event.splitlines() if row.startswith('PARTNAME=')]
            if len(labels) != 1 or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', labels[0]):
                raise ValueError('Missing or duplicate factory partition label')
            values['label'] = labels[0]
        except (OSError, ValueError, UnicodeError):
            errors.append('partitions.' + entry.name + '.label')
        partitions[entry.name] = values
    return partitions, errors


def capture_storage_network(stock, result):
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
    result['partitions'], partition_errors = partition_inventory(stock)
    result['errors'].extend(partition_errors)
    result['kernel_sha256'] = {}
    for name in ('bootA', 'bootB'):
        try:
            result['kernel_sha256'][name] = stock.sha256('/dev/by-name/' + name)
        except (OSError, ValueError):
            result['errors'].append('kernel_sha256.' + name)


def capture_bound_devices(stock, result):
    result['bound_devices'] = {}
    for bus in ('platform', 'sdio', 'usb', 'mdio_bus', 'i2c', 'spi'):
        pairs = []
        for driver in stock.paths('/sys/bus/' + bus + '/drivers/*'):
            for entry in driver.iterdir():
                if entry.is_symlink() and entry.is_dir() and entry.name != 'module':
                    pairs.append([driver.name, entry.name])
        result['bound_devices'][bus] = sorted(pairs)


def capture(stock=None, include_regulatory=False):
    stock = stock or Stock()
    result = {'schema': 2, 'runtime': {'python_version': list(sys.version_info[:3]),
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
    capture_storage_network(stock, result)
    capture_bound_devices(stock, result)
    if include_regulatory:
        result['wifi_regulatory'] = wifi_regulatory(stock)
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
    if before.get('schema') != after.get('schema'):
        changed.append('baseline_schema')
    addresses = lambda sample: {name: fields.get('address') for name, fields in sample.get('network', {}).items()}
    if addresses(before) != addresses(after):
        changed.append('network_addresses')
    errors = sorted(set(before.get('errors', []) + after.get('errors', [])))
    return {'status': 'inconclusive' if errors else 'failed' if changed else 'passed',
            'changed_fields': changed, 'unavailable_fields': errors,
            'scope': 'Stock inventory repeatability only; kernel trial and recovery were not tested.'}


def tree_nodes(data, start, end, strings, strings_end, string_size):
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
    return nodes, properties


def tree_description(data):
    """Parse bounded FDT properties/reservations without retaining layout padding."""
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
    nodes, properties = tree_nodes(data, start, end, strings, strings_end, string_size)
    return {'boot_cpu': cpu, 'reservations': reservations, 'nodes': sorted(nodes),
            'properties': [[path, name, value] for (path, name), value in sorted(properties.items())]}


def tree_fingerprint(data):
    """Hash all parsed FDT properties/reservations, excluding layout and unused memory."""
    canonical = tree_description(data)
    digest = hashlib.sha256(json.dumps(canonical, separators=(',', ':'), sort_keys=True).encode()).hexdigest()
    return {'schema': 1, 'sha256': digest, 'nodes': len(canonical['nodes']), 'properties': len(canonical['properties'])}


def support_value(read, pattern):
    try:
        matches = re.findall(pattern, read(), re.M)
        return matches[0] if len(matches) == 1 else 'unknown'
    except (OSError, ValueError, subprocess.SubprocessError):
        return 'unknown'


def optional_detail(read):
    """Keep optional diagnostic failures outside the installation decision."""
    try:
        return read()
    except Exception:
        # A broken sysfs entry or helper must never stop the installer.
        # Never publish exception text (it may contain private paths).
        return 'unknown'


def hardware_details(stock):
    """Bounded read-only kernel attributes. Never scan buses or query controllers."""
    fields = {}
    for label, path, pattern in (
            ('Running kernel', '/proc/sys/kernel/osrelease', r'[0-9][A-Za-z0-9_.+-]{1,79}'),
            ('eMMC product', '/sys/block/mmcblk0/device/name', r'[A-Za-z0-9_-]{1,12}'),
            ('eMMC manufacturer', '/sys/block/mmcblk0/device/manfid', r'0x[0-9a-fA-F]{1,8}'),
            ('eMMC revision', '/sys/block/mmcblk0/device/hwrev', r'0x[0-9a-fA-F]{1,8}'),
            ('eMMC sectors', '/sys/block/mmcblk0/size', r'[0-9]{1,12}')):
        fields[label] = optional_detail(lambda: support_value(
            lambda: stock.read(path, 128), r'\A' + pattern + r'\Z'))

    def compatible():
        data = stock.read('/proc/device-tree/compatible', 512, binary=True)
        names = data.rstrip(b'\0').decode('ascii').split('\0')
        return ', '.join(name for name in names[:6] if re.fullmatch(
            r'[a-zA-Z0-9_-]{1,16},[a-zA-Z0-9_.+-]{1,40}', name)) or 'unknown'

    fields['Device tree compatible'] = optional_detail(compatible)
    return fields


def bus_location(node, bus, stock):
    """Extract numeric topology only. Never print a sysfs path."""
    if bus == 'i2c' and re.fullmatch(r'[0-9]{1,3}-[0-9a-f]{4}', node.name):
        return ' at ' + node.name
    if bus != 'usb':
        return ''
    path = node.resolve(strict=True)
    controller = next((p.name for p in path.parents if re.fullmatch(
        r'[0-9a-fA-F]{6,8}\.(?:usb|(?:ehci|ohci)[0-9]-controller)', p.name)), None)
    port = path.parent if ':' in path.name else path
    if not controller or not re.fullmatch(r'[0-9]+-[0-9]{1,2}(?:\.[0-9]{1,2}){0,6}', port.name):
        return ''
    speed = optional_detail(lambda: support_value(lambda: stock.read(str(port / 'speed'), 16),
                                                  r'\A(?:1\.5|12|480|5000|10000)\Z'))
    return ' at ' + controller + '/' + port.name.split('-', 1)[1] + (
        ' ' + speed + ' Mbps' if speed != 'unknown' else '')


def support_devices(stock, bus):
    """Only expose product IDs and driver names. USB paths can contain serials."""
    try:
        nodes = stock.paths('/sys/bus/' + bus + '/devices/*')
    except OSError:
        return 'unknown'
    devices = set()
    for node in nodes[:64]:
        try:
            alias = stock.read(str(node / 'modalias'), 128)
            if bus == 'i2c' and alias.startswith('of:'):
                alias = 'i2c:' + stock.read(str(node / 'name'), 48)
            match = re.fullmatch(r'(sdio:c[0-9a-fA-F]{2}v[0-9a-fA-F]{4}d[0-9a-fA-F]{4}|'
                                 r'i2c:[A-Za-z0-9_.-]{1,48}|usb:v[0-9A-F]{4}p[0-9A-F]{4}d[0-9A-F]{4})'
                                 r'(?:dc[0-9A-F]{2}dsc[0-9A-F]{2}dp[0-9A-F]{2}ic[0-9A-F]{2}'
                                 r'isc[0-9A-F]{2}ip[0-9A-F]{2}in[0-9A-F]{2})?', alias)
            if not match:
                continue
            driver = (node / 'driver').resolve(strict=True).name if (node / 'driver').is_symlink() else 'unbound'
            if re.fullmatch(r'[a-zA-Z0-9_.-]{1,48}', driver):
                location = optional_detail(lambda: bus_location(node, bus, stock))
                devices.add(f'{match[1]} ({driver})' + (location if location != 'unknown' else ''))
        except (OSError, RuntimeError, ValueError):
            continue
    if len(nodes) > 64:
        devices.add('[partial]')
    return ', '.join(sorted(devices)) or 'unknown'


RS485_GROUPS = ('Motors', 'Belts', 'RFIDs', 'CFSs')


def stock_rs485(stock, *, addresses=False):
    """Read only firmware identifiers from the last stock mcu_util_485 scan."""
    return rs485_records(inventory_cache(stock, '/tmp/.485_mcu_version'), addresses)


def rs485_records(data, addresses):
    versions = {}
    for group in RS485_GROUPS:
        records = data.get(group) if isinstance(data, dict) else None
        if not isinstance(records, (list, dict)):
            continue
        if isinstance(records, dict):
            records = records.values()
        found = []
        for record in records:
            if not isinstance(record, dict):
                continue
            version = record.get('version') or record.get('cur_ver') or record.get('app_ver')
            if isinstance(version, str) and re.fullmatch(
                    r'(?:(?:mot|bet|rfd|cfs)[0-9]_[0-9]{3}_[A-Z][0-9]{2}-)?'
                    r'(?:mot|bet|rfd|cfs)[0-9]_[0-9]{3}_[0-9]{3}', version):
                address = record.get('addr')
                if addresses and group == 'Motors' and isinstance(address, (int, str)) and re.fullmatch(r'[0-9]{1,3}', str(address)):
                    version = 'addr ' + str(address) + ' ' + version
                found.append(version)
        if found:
            versions[group] = found[:16]
    return versions


def cfs_warning(snapshot):
    versions = snapshot.get('CFSs (stock cache)', '').split(', ')
    if any(v.endswith(('cfs0_000_113', 'cfs0_000_122')) for v in versions):
        return ('The stock cache lists older CFS firmware with four-byte status replies. '
                'K2 Unlocked expects six bytes. Check and update the connected CFS in stock '
                'Creality before relying on CFS status.')


def local_mcu_versions(port=7125):
    """Read Klipper's reported versions over loopback without opening serial ports."""
    import http.client
    if type(port) is not int or port not in (7125, 7126):
        return {}
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
    try:
        conn.request('GET', '/printer/objects/query?mcu=mcu_version&mcu%20nozzle_mcu=mcu_version')
        response = conn.getresponse()
        if response.status != 200:
            return {}
        data = response.read(8193)
        if len(data) > 8192:
            return {}
        status = json.loads(data)['result']['status']
        versions = {}
        for key in ('mcu', 'mcu nozzle_mcu'):
            value = status.get(key, {}).get('mcu_version')
            if isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9._+-]{1,96}', value):
                versions[key] = value
        return versions
    except (http.client.HTTPException, OSError, TypeError, ValueError, KeyError, AttributeError, RecursionError):
        return {}
    finally:
        conn.close()


def inventory_cache(stock, path):
    result = optional_detail(lambda: json.loads(stock.read(path, 16384)))
    return result if isinstance(result, dict) else {}


def camera_details(stock, item):
    if not isinstance(item, dict):
        return 'no stock record'
    details = [item[k] for k in ('manufactory', 'cur_version')
               if isinstance(item.get(k), str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,32}', item[k])]
    node = item.get('video_node')
    if isinstance(node, str) and re.fullmatch(r'/dev/(?:v4l/by-id/(?:main|sub)-)?video[0-9]{1,2}', node):
        device = optional_detail(lambda: str(Path(node).resolve(strict=True)))
        if re.fullmatch(r'/dev/video[0-9]{1,2}', device):
            details.append(device)
            formats = optional_detail(lambda: stock.command(['/usr/bin/v4l2-ctl', '-d', device, '--list-formats']))
            codes = re.findall(r"^\s*\[\d+\]: '([A-Z0-9 ]{4})'", formats, re.M)
            details.append('/'.join(codes[:16]) or 'formats unavailable')
    return ', '.join(details) or 'unavailable'


def stock_peripherals(stock, cameras=None):
    """Read the stock MCU query results. Never contend with Klipper for a UART."""
    versions = {}
    try:
        data = json.loads(stock.read('/tmp/.mcu_version', 8192))
        for role in ('mcu0', 'noz0', 'bed0', 'extruder'):
            record = data.get(role) if isinstance(data, dict) else None
            version = record.get('version') if isinstance(record, dict) else None
            if isinstance(version, str) and re.fullmatch(
                    r'(?:mcu0|noz0|bed0|mot[0-9])_\d{3}_[A-Z]\d{2}-(?:mcu0|noz0|bed0|mot[0-9])_\d{3}_\d{3}', version):
                versions[role] = version
    except (OSError, ValueError, RecursionError):
        pass
    result = {'stock_mcu_versions': versions}
    try:
        if cameras is None:
            cameras = inventory_cache(stock, '/tmp/.cam_version')
        for role in ('main_cam', 'sub_cam'):
            item = cameras.get(role) if isinstance(cameras, dict) else None
            if isinstance(item, dict):
                result[role] = {key: item[key] for key in ('manufactory', 'cur_version')
                                if isinstance(item.get(key), str) and
                                re.fullmatch(r'[A-Za-z0-9_.-]{1,32}', item[key])}
    except (OSError, ValueError, RecursionError):
        pass
    return result


def peripheral_details(stock):
    fields = {}
    cameras = inventory_cache(stock, '/tmp/.cam_version')
    versions = stock_peripherals(stock, cameras)['stock_mcu_versions']
    live = optional_detail(lambda: stock.reported_versions())
    for key, label, api in (('mcu0', 'Main MCU', 'mcu'), ('noz0', 'Nozzle MCU', 'mcu nozzle_mcu'),
                            ('bed0', 'Bed MCU', None), ('extruder', 'Extruder motor', None)):
        cached = versions.get(key)
        value = live.get(api) if isinstance(live, dict) else None
        if cached:
            fields[label + ' (stock cache)'] = cached
        if isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9._+-]{1,96}', value):
            fields[label + ' (Klipper)'] = value
        elif label + ' (stock cache)' not in fields:
            fields[label] = 'unavailable'
    for role, label in [('main_cam', 'Chamber camera'), ('sub_cam', 'Nozzle camera')]:
        fields[label + ' (stock cache)'] = optional_detail(lambda: camera_details(stock, cameras.get(role)))
    return fields


def support_snapshot(stock):
    snapshot = optional_detail(lambda: _support_snapshot(stock))
    return snapshot if isinstance(snapshot, dict) else {'Hardware inventory': 'unavailable'}


def _support_snapshot(stock):
    """Read stock identifiers before staging without contacting any controllers."""
    values = {}
    for key, pattern in [('model', r'F[0-9]{3}'), ('board', r'CR[A-Z0-9]{6,24}'), ('struct_ver', r'[0-9]{1,3}')]:
        values[key] = support_value(lambda: stock.command(['/usr/bin/keybox', '-r', key]),
                                    rf'^(?:\[sst\] )?{key} = ({pattern})$')
    values['Creality firmware'] = support_value(lambda: stock.command(['fw_printenv', '-n', 'version']),
                                               r'^V?[0-9]{1,4}(?:\.[0-9]{1,4}){2,4}$')
    values['LCD'] = support_value(lambda: stock.read('/proc/cmdline'),
                                  r'(?:^|\s)lcm_id=([a-z0-9_]{1,64})(?=\s|$)')
    values['Root slot'] = support_value(lambda: stock.read('/proc/cmdline'),
                                        r'(?:^|\s)root=/dev/mmcblk0p([67])(?=\s|$)')
    values['Root slot'] = {'6': 'A', '7': 'B'}.get(values['Root slot'], 'unknown')
    cache = inventory_cache(stock, '/tmp/.485_mcu_version')
    peripherals = optional_detail(lambda: rs485_records(cache, addresses=True))
    if isinstance(peripherals, dict):
        for group, versions in peripherals.items():
            values[group + ' (stock cache)'] = ', '.join(versions)
    details = optional_detail(lambda: peripheral_details(stock))
    if isinstance(details, dict):
        values.update(details)
    for group in RS485_GROUPS:
        if not isinstance(peripherals, dict) or group not in peripherals:
            values[group + ' (stock cache)'] = 'no entries' if cache.get(group) in ([], {}) else 'unavailable'
    values.update(hardware_details(stock))
    for bus in ('sdio', 'usb', 'i2c'):
        values[bus.upper()] = optional_detail(lambda: support_devices(stock, bus))
    return values


def support_report(snapshot, outcome, error=None):
    # Error text may include command arguments or paths. Keep it outside the shareable block.
    lines = ['--- Hardware report ---', 'Result: ' + outcome]
    if error is not None:
        text = str(error).lower()
        fields = ('panel', 'firmware version', 'sdio', 'wi-fi', 'broadcom', 'aic', 'filament',
                  'model', 'partition', 'root slot', 'boot', 'storage', 'checksum', 'package')
        lines.append('Check: ' + next((field for field in fields if field in text), 'other'))
    lines.extend(inventory_lines(snapshot))
    return '\n'.join(lines + report_footer())


def inventory_lines(snapshot):
    lines = [f'{key}: {value}' for key, value in snapshot.items()]
    warning = cfs_warning(snapshot)
    if warning:
        lines.append(warning)
    return lines


def report_footer():
    return [
        '--- End hardware report ---',
        '',
        'Help us track which hardware works and which needs support.',
        'Please submit a compatibility report on GitHub, even if everything worked.',
        'https://github.com/carmanspb/k2-unlocked/issues/new?template=printer_compatibility.yml',
        'Review the block above and paste it into the Hardware report field.',
        'GitHub issues are public. Keep full logs, ZIP files and backups private.',
    ]


def wireless_status(stock, interface=Path('/sys/class/net/wlan0')):
    """Inspect a running link without scanning, reconnecting or reporting peer details."""
    try:
        alias = stock.read(str(interface / 'device/modalias'), 128)
        driver = (interface / 'device/driver').resolve(strict=True).name
    except (OSError, ValueError, RuntimeError):
        return 'interface or driver unavailable'
    expected = {'sdio:c00v02D0dA9BF': 'brcmfmac', 'sdio:c07vC8A1dC08D': 'aicwf_sdio',
                'sdio:c07vC8A1d0082': 'aicwf_sdio'}.get(alias)
    if expected is None:
        return 'unrecognized SDIO device'
    if driver != expected:
        return 'unexpected driver binding'
    try:
        link = stock.command(['iw', 'dev', 'wlan0', 'link'])
    except (OSError, ValueError, subprocess.SubprocessError):
        return driver + ' bound, association unknown'
    if link.startswith('Connected to '):
        return driver + ' bound, associated'
    if link.startswith('Not connected'):
        return driver + ' bound, disconnected'
    return driver + ' bound, association unknown'


def running_report(stock):
    fields = support_snapshot(stock)
    if Path('/etc/k2-unlocked').is_dir():
        fields.pop('Creality firmware', None)
        fields['K2 Unlocked Wi-Fi'] = wireless_status(stock)
    return support_report(fields, 'Read-only inventory (no installation or trial requested)')
