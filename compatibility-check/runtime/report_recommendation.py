# SPDX-License-Identifier: GPL-3.0-only
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Optional physical evidence for report recommendations; never a trial gate."""
import hashlib
import json
import os
import re
import stat

import baseline

SNAPSHOT = '.confirmed-hardware.json'
MAX_SNAPSHOT = 128 * 1024
MAX_REGISTRY = 64 * 1024
CAPABILITIES = {
    'boot': 'mainboard and boot setup',
    'display_touch': 'display and touchscreen',
    'wifi_registration': 'Wi-Fi registration',
    'chamber_camera': 'chamber camera',
    'udisk': 'printer storage',
}
MODEL = {'k2-plus': 'F008', 'k2-pro': 'F012', 'k2': 'F021'}
VERSION = r'[0-9]+\.[0-9]+\.[0-9]+'
ALIAS = r'sdio:c[0-9a-fA-F]{2}v[0-9a-fA-F]{4}d[0-9a-fA-F]{4}'
DRIVER = r'[A-Za-z0-9_.-]{1,40}'
STOCK_VERSION = r'[0-9]+(?:\.[0-9]+){2,3}'


def matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def integer(value, minimum=0):
    return type(value) is int and minimum <= value < 2**63


def keys(value, expected):
    return isinstance(value, dict) and set(value) == set(expected)


def unique_object(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError('Duplicate registry key')
        record[key] = value
    return record


def valid_partitions(rows):
    return (isinstance(rows, list) and 0 < len(rows) <= 32 and
            all(isinstance(row, list) and len(row) == 4 and
                integer(row[0], 1) and matches(r'[A-Za-z0-9_-]{1,64}', row[1]) and
                integer(row[2]) and integer(row[3], 1) for row in rows) and
            len({r[0] for r in rows}) == len(rows) and len({r[1] for r in rows}) == len(rows) and
            rows == sorted(rows))


def valid_capability(name, value):
    if name == 'boot':
        return value is True
    if name == 'display_touch':
        return (keys(value, ('panel', 'touch', 'address')) and
                matches(r'[a-z0-9_]{1,64}', value['panel']) and
                value['touch'] == 'goodix-gt911' and value['address'] == '0014')
    if name == 'wifi_registration':
        if not keys(value, ('radio', 'functions')) or value['radio'] not in (
                'ap6256', 'ap6212a', 'aic8800dc', 'aic8800d80'):
            return False
        rows = value['functions']
        return (isinstance(rows, list) and len(rows) == 2 and
                all(isinstance(row, list) and len(row) == 3 and
                    type(row[0]) is int and row[0] == index and
                    matches(ALIAS, row[1]) and matches(DRIVER, row[2])
                    for index, row in enumerate(rows, 1)))
    if name == 'chamber_camera':
        return (keys(value, ('vid_pid', 'revision', 'route', 'speed', 'mode')) and
                matches(r'[0-9a-f]{4}:[0-9a-f]{4}', value['vid_pid']) and
                matches(r'[0-9a-f]{4}', value['revision']) and
                value['route'] == '4101000.usb/1' and value['speed'] == '480' and
                value['mode'] in ('h264-1080p15', 'h264-720p15'))
    if name == 'udisk':
        return (keys(value, ('product', 'manufacturer', 'revision', 'sectors',
                            'logical_block_size', 'partitions')) and
                matches(r'[A-Za-z0-9_-]{1,12}', value['product']) and
                matches(r'[0-9a-f]{1,8}', value['manufacturer']) and
                matches(r'[0-9a-f]{1,8}', value['revision']) and
                integer(value['sectors'], 1) and integer(value['logical_block_size'], 1) and
                valid_partitions(value['partitions']))
    return False


def valid_evidence(value):
    if not isinstance(value, dict) or value.get('kind') != 'physical':
        return False
    if value.get('source') == 'maintainer-verified-physical-report':
        return keys(value, ('kind', 'source', 'sha256')) and matches('[0-9a-f]{64}', value['sha256'])
    return (keys(value, ('kind', 'source')) and
            matches(r'https://github.com/carmanspb/k2-unlocked/issues/[0-9]+(?:#issuecomment-[0-9]+)?',
                    value['source']))


def read_registry(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_REGISTRY:
        raise ValueError('Invalid registry size')
    registry = json.loads(raw, object_pairs_hook=unique_object)
    if (not keys(registry, ('schema', 'reports')) or type(registry['schema']) is not int or
            registry['schema'] != 1 or not isinstance(registry['reports'], list) or
            len(registry['reports']) > 128):
        raise ValueError('Invalid physical hardware registry')
    for record in registry['reports']:
        if (not keys(record, ('model', 'board', 'structure', 'stock_firmware', 'kernel',
                             'evidence', 'capabilities')) or record['model'] not in MODEL.values() or
                not matches(r'CR[A-Z0-9]{6,24}', record['board']) or
                not matches(r'[0-9]{1,3}', record['structure']) or
                not matches(STOCK_VERSION, record['stock_firmware']) or
                not matches(VERSION, record['kernel']) or not valid_evidence(record['evidence']) or
                not isinstance(record['capabilities'], dict) or not record['capabilities'] or
                not all(valid_capability(name, value) for name, value in record['capabilities'].items())):
            raise ValueError('Invalid physical hardware evidence record')
    return registry


def load_snapshot(package):
    """A snapshot is advisory and tied to the installed bundle, not a boot input.

    The materialized manifest timestamp distinguishes a same-tag reinstall
    if optional stale-sidecar invalidation itself failed.
    """
    if package.name != 'bundle':
        return None
    try:
        with os.fdopen(os.open(package.parent / SNAPSHOT,
                              os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC), 'rb') as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
                    info.st_nlink != 1 or info.st_mode & 0o077 or info.st_size > MAX_SNAPSHOT):
                return None
            content = stream.read(MAX_SNAPSHOT + 1)
        if len(content) != info.st_size:
            return None
        snapshot = json.loads(content, object_pairs_hook=unique_object)
        with (package / 'release.json').open('rb') as manifest_file:
            manifest = manifest_file.read(256 * 1024 + 1)
        if (len(manifest) > 256 * 1024 or not keys(snapshot, ('manifest_sha256', 'manifest_mtime_ns', 'registry')) or
                snapshot['manifest_sha256'] != hashlib.sha256(manifest).hexdigest() or
                snapshot['manifest_mtime_ns'] != (package / 'release.json').stat().st_mtime_ns or
                not isinstance(snapshot['registry'], str)):
            return None
        raw = snapshot['registry'].encode('utf-8')
        return read_registry(raw), hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
        return None


def context(result):
    stock = result.get('stock_hardware', {})
    assessment = result.get('initial_assessment', {})
    model = MODEL.get(result.get('model'))
    board, structure = stock.get('board'), stock.get('structure')
    version = stock.get('firmware')
    if not isinstance(version, str):
        return None
    version = version.removeprefix('V')
    if (not model or (assessment.get('model'), assessment.get('board'), assessment.get('struct_ver')) !=
            (model, board, structure) or not matches(r'CR[A-Z0-9]{6,24}', board) or
            not matches(r'[0-9]{1,3}', structure) or not matches(STOCK_VERSION, version) or
            assessment.get('Creality firmware', '').removeprefix('V') != version):
        return None
    return model, board, structure, version


def display_touch(result):
    stock = result['stock_hardware']
    assessment = result['initial_assessment']
    panel = result.get('panel')
    if (not matches(r'[a-z0-9_]{1,64}', panel) or assessment.get('LCD') != panel or
            result.get('touch_targets') != 5 or assessment.get('Touch input registered') not in
            ('gt9xxnew_ts', 'gt9xx_ts', 'Goodix Capacitive TouchScreen')):
        return None
    # Stock and trial bus numbers can differ. Require the bound controller at
    # its actual hardware address, not an unbound alternative in the stock DT.
    bound = [item for item in stock.get('i2c', [])
             if item.get('driver') in ('gt9xxnew_ts', 'gt9xx_ts', 'Goodix-TS') and
             re.search(r'/[0-9]+-0014$', item.get('path', ''))]
    trial = [item for item in result.get('trial_devices', [])
             if re.fullmatch(r'i2c:goodix-gt911 driver=Goodix-TS at [0-9]+-0014', item)]
    if len(bound) == len(trial) == 1:
        return {'panel': panel, 'touch': 'goodix-gt911', 'address': '0014'}
    return None


def wifi_registration(result):
    stock = result['stock_hardware']
    if (result.get('wifi_status') != 'registered-down' or
            stock.get('sdio_inventory_complete') is not True):
        return None
    functions, cards = [], set()
    for index, role in ((1, 'required Wi-Fi primary'), (2, 'required Wi-Fi secondary')):
        rows = [row for row in result.get('trial_sdio', []) if row.get('role') == role]
        if len(rows) != 1:
            return None
        row = rows[0]
        address, alias, driver = row.get('address'), row.get('alias'), row.get('driver')
        if (not matches(r'mmc[0-9]+:[0-9a-fA-F]{4}:' + str(index), address) or
                not matches(ALIAS, alias) or not matches(DRIVER, driver) or
                driver != row.get('expected_driver')):
            return None
        fitted = [item for item in stock.get('sdio', []) if item.get('modalias') == alias and
                  re.search(r'/mmc[0-9]+:[0-9a-fA-F]{4}:' + str(index) + '$', item.get('path', ''))]
        if len(fitted) != 1:
            return None
        cards.add(address.rsplit(':', 1)[0])
        functions.append([index, alias, driver])
    if len(cards) != 1:
        return None
    identity = {'radio': result.get('wifi_radio'), 'functions': functions}
    return identity if valid_capability('wifi_registration', identity) else None


def chamber_camera(result):
    device = result.get('chamber_device', '')
    match = re.fullmatch(r'chamber-usb=([0-9a-fA-F]{4}):([0-9a-fA-F]{4}) rev=([0-9a-fA-F]{4}) '
                         r'mode=(h264-(?:720|1080)p15)', device)
    if not match or not matches(r'uvc-capture-summary 30 frames 0 errors [0-9]+ ms',
                                result.get('chamber_capture')):
        return None
    vendor, product, revision, mode = match.groups()
    vendor, product, revision = vendor.lower(), product.lower(), revision.lower()
    fitted = [item for item in result['stock_hardware'].get('usb', [])
              if (item.get('idVendor'), item.get('idProduct'), item.get('bcdDevice'), item.get('speed')) ==
              (vendor, product, revision, '480') and
              re.search(r'/4101000\.(?:usb|ehci[0-9]-controller)/.*/[0-9]+-1$', item.get('path', ''))]
    trial = [item for item in result.get('trial_devices', []) if item.lower() ==
             f'usb:v{vendor}p{product} driver=uvcvideo at 4101000.usb/1']
    if len(fitted) == len(trial) == 1:
        return {'vid_pid': vendor + ':' + product, 'revision': revision,
                'route': '4101000.usb/1', 'speed': '480', 'mode': mode}
    return None


def udisk(result):
    fields = result['initial_assessment']
    if fields.get(baseline.PARTITION_REPORT_STATUS) != 'complete':
        return None
    rows = []
    for key, value in fields.items():
        if not re.fullmatch(baseline.PARTITION_REPORT_KEY, key):
            continue
        match = re.fullmatch(r'number ([0-9]+), label ([A-Za-z0-9_-]{1,64}), '
                             r'start ([0-9]+), sectors ([0-9]+)', value)
        if not match or not baseline.valid_partition_report(key, value):
            return None
        number, label, start, sectors = match.groups()
        rows.append([int(number), label, int(start), int(sectors)])
    numbers = {}
    for field, name, radix, pattern in (
        ('eMMC manufacturer', 'manufacturer', 16, r'0x[0-9a-fA-F]{1,8}'),
        ('eMMC revision', 'revision', 16, r'0x[0-9a-fA-F]{1,8}'),
        ('eMMC sectors', 'sectors', 10, r'[0-9]{1,20}'),
        ('eMMC logical block size (bytes)', 'logical_block_size', 10, r'[0-9]{1,7}'),
    ):
        value = fields.get(field)
        if not matches(pattern, value):
            return None
        number = int(value, radix)
        numbers[name] = f'{number:x}' if radix == 16 else number
    identity = {'product': fields.get('eMMC product'), **numbers, 'partitions': sorted(rows)}
    return identity if valid_capability('udisk', identity) else None


def recommendation(result, snapshot):
    """Only fully confirmed successful checks can omit the report request."""
    base = {'schema': 1, 'decision': 'request'}
    if result.get('status') != 'passed' or result.get('stock_restored') is not True:
        return dict(base, reason='trial-not-passed')
    if snapshot is None:
        return dict(base, reason='registry-unavailable')
    try:
        registry, digest = snapshot
        checks = result.get('checks', {})
        if (result.get('verdict_policy') != 'required-checks-v1' or
                result.get('trial_inventory_stage') != 'settled' or
                result.get('stock_hardware', {}).get('truncated') or
                any(checks.get(key) != 'passed' for key in (
                    'stock_preflight', 'staged', 'boot', 'kernel_version', 'test_filesystem',
                    'device_tree', 'startup', 'kernel_log', 'evidence_log', 'default_slot', 'inactive_slot',
                    'panel', 'display_readback', 'touchscreen_found', 'touchscreen', 'chamber_camera', 'udisk'))):
            return dict(base, reason='incomplete-evidence')
        key = context(result)
        kernel = re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-k2unlocked-(' + VERSION + ')', result.get('kernel', ''))
        if not key or not kernel:
            return dict(base, reason='incomplete-evidence')
        known = [row for row in registry['reports'] if
                 (row['model'], row['board'], row['structure']) == key[:3] and
                 tuple(map(int, row['kernel'].split('.'))) <= tuple(map(int, kernel[1].split('.')))]
        identities = {'boot': True, 'display_touch': display_touch(result),
                      'chamber_camera': chamber_camera(result), 'udisk': udisk(result)}
        stock = result['stock_hardware']
        if not (checks.get('wifi_registration') == 'not-applicable' and
                result.get('wifi_status') == 'not-applicable-no-radio' and
                stock.get('sdio_inventory_complete') is True and stock.get('stock_wlan0') == 'absent' and
                stock.get('sdio') == []):
            identities['wifi_registration'] = (wifi_registration(result)
                                                 if checks.get('wifi_registration') == 'passed' else None)
        # A newer stock release alone does not change a physical panel, camera
        # or eMMC identity. Wi-Fi is different: the trial uses stock radio files.
        unconfirmed = [name for name in CAPABILITIES if name in identities and
                       (identities[name] is None or not any(
                           row['capabilities'].get(name) == identities[name] and
                           (name != 'wifi_registration' or row['stock_firmware'] == key[3])
                           for row in known))]
        if unconfirmed:
            return dict(base, reason='unconfirmed-hardware', unconfirmed=unconfirmed, registry_sha256=digest)
        return dict(base, decision='not-needed', reason='confirmed-hardware', registry_sha256=digest)
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        return dict(base, reason='incomplete-evidence')


def report_footer(result):
    footer = baseline.report_footer()
    record = result.get('report_recommendation', {})
    if not isinstance(record, dict) or record.get('schema') != 1 or result.get('status') != 'passed':
        return footer
    if (record.get('decision') == 'not-needed' and record.get('reason') == 'confirmed-hardware' and
            result.get('stock_restored') is True and
            all(result.get('checks', {}).get(key) == 'passed' for key in ('default_slot', 'inactive_slot')) and
            matches('[0-9a-f]{64}', record.get('registry_sha256'))):
        return [footer[0], '', 'Your tested hardware already has physical confirmation. No compatibility report is needed.',
                'Keep the results ZIP for reference. If you experience a problem, report it on GitHub.',
                footer[4], footer[-1]]
    unconfirmed = record.get('unconfirmed')
    if (record.get('decision') == 'request' and record.get('reason') == 'unconfirmed-hardware' and
            isinstance(unconfirmed, list) and unconfirmed and all(isinstance(name, str) and name in CAPABILITIES for name in unconfirmed)):
        footer[3] = 'Please submit a compatibility report. Hardware awaiting confirmation: ' + ', '.join(
            CAPABILITIES[name] for name in unconfirmed) + '.'
    return footer
