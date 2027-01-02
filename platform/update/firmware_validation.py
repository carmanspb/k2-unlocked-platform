"""Read-only checks shared by the downloaded handoff and maintenance initramfs."""
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import zipfile

import baseline
import device_tree

MODELS = {'k2-plus': b'creality,k2plus', 'k2-pro': b'creality,k2pro'}
REPORT = 'K2-update-report'


def console_marker(event):
    """Best-effort kernel log only; safe after source filesystems are frozen."""
    try:
        fd = os.open('/dev/kmsg', os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            if stat.S_ISCHR(info.st_mode) and info.st_rdev == os.makedev(1, 11):
                os.write(fd, ('<6>K2 upgrade: ' + event + '\n').encode('ascii'))
        finally:
            os.close(fd)
    except (OSError, UnicodeError):
        pass


def failure_class(error):
    """Bounded diagnostic category; never print exception text or arguments."""
    if isinstance(error, subprocess.CalledProcessError):
        code = error.returncode
        return 'command failed (exit=%d)' % code if isinstance(code, int) and -255 <= code <= 255 else 'command failed'
    if isinstance(error, OSError):
        number = error.errno
        return 'OS error (errno=%d)' % number if isinstance(number, int) and 0 <= number <= 4095 else 'OS error'
    if isinstance(error, ValueError):
        return 'verification failed'
    if isinstance(error, RuntimeError):
        return 'unexpected return'
    return 'operation interrupted'


def model_for(tree):
    names = [name for name, tag in MODELS.items() if tag in tree.split(b'\0')]
    if len(names) != 1:
        raise ValueError('Ambiguous printer model')
    return names[0]


def properties(blob):
    return {(path, key): bytes.fromhex(value)
            for path, key, value in device_tree.tree_description(blob)['properties']}


def hardware_digest(blob):
    # The ARM selector strips the embedded trees from the active Plus tree.
    embedded = {('/', 'creality,k2pro-dtb'), ('/', 'creality,k2-dtb')}
    items = [(path, key, value.hex()) for (path, key), value in properties(blob).items()
             if path != '/chosen' and (path, key) not in embedded]
    return hashlib.sha256(json.dumps(items).encode()).hexdigest()


def candidate_trees(boot):
    size = struct.unpack_from('<I', boot, 8)[0]
    end = struct.unpack_from('<I', boot, 2048 + 44)[0]
    outer = 2048 + ((size + 2047) & ~2047)
    length = struct.unpack_from('<I', boot, 1648)[0]
    plus = boot[2048 + end:2048 + size]
    loader = boot[outer:outer + length]
    if properties(plus) != properties(loader):
        raise ValueError('Bootloader and kernel hardware descriptions disagree')
    trees = {'k2-plus': plus, 'k2-pro': properties(plus)['/', 'creality,k2pro-dtb']}
    for name, blob in trees.items():
        if model_for(properties(blob)['/', 'compatible']) != name:
            raise ValueError('Wrong board in boot image')
    return trees


def reserved_tree(candidate, current):
    """Preserve all live firmware reservations, as the normal ARM selector does."""
    old = device_tree.tree_description(current)['reservations']
    new = device_tree.tree_description(candidate)['reservations']
    extra = b''.join(struct.pack('>QQ', *pair) for pair in old if pair not in new)
    if not extra:
        return candidate
    total, start, strings, reserve = struct.unpack_from('>4I', candidate, 4)
    data = bytearray(candidate[:reserve] + extra + candidate[reserve:])
    struct.pack_into('>III', data, 4, total + len(extra), start + len(extra), strings + len(extra))
    if not all(pair in device_tree.tree_description(data)['reservations'] for pair in old):
        raise ValueError('Lost firmware reservation')
    return bytes(data)


def inventory():
    stock = baseline.Stock()
    fields = baseline.hardware_details(stock)
    for bus in ('usb', 'sdio', 'i2c'):
        fields[bus.upper()] = baseline.support_devices(stock, bus)
    return fields


def report_text(report):
    status = report['status']
    if status == 'Update interrupted. Check K2-upgrade.log':
        status = 'Upgrade interrupted. Check K2-upgrade.log'
    lines = ['K2 firmware upgrade', 'Status: ' + status]
    lines.extend(baseline.inventory_lines(report['hardware']))
    if 'candidate' in report:
        lines.append('Candidate kernel hardware')
        lines.extend(f'{key}: {value}' for key, value in report['candidate'].items())
    lines.append('================ UPGRADE CHECKS ================')
    lines.extend(f'{key}: {value}' for key, value in report['checks'].items())
    lines.extend(['', 'Review this report before sharing it on GitHub.',
                  'https://github.com/carmanspb/k2-unlocked/issues/new?template=printer_compatibility.yml'])
    return '\n'.join(lines) + '\n'


def publish(mount, name, write):
    temp = mount / ('.k2-report-' + os.urandom(12).hex())
    try:
        with os.fdopen(os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'wb') as stream:
            write(stream)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(mount / name)
    finally:
        temp.unlink(missing_ok=True)


def save(mount, report, status):
    report['status'] = status
    data = json.dumps(report, sort_keys=True, indent=2).encode()
    text = report_text(report).encode()

    def bundle(stream):
        with zipfile.ZipFile(stream, 'w') as archive:
            archive.writestr('report.txt', text)
            archive.writestr('report.json', data)

    publish(mount, REPORT + '.json', lambda stream: stream.write(data))
    publish(mount, REPORT + '.txt', lambda stream: stream.write(text))
    publish(mount, REPORT + '.zip', bundle)
    fd = os.open(mount, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return hashlib.sha256(data).hexdigest()


def resume(mount, arguments):
    tokens = [a for a in arguments.split() if a.startswith('k2_hw=')]
    fd = os.open(mount / (REPORT + '.json'), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('Invalid firmware upgrade report')
        data = stream.read(65537)
    if len(data) > 65536 or tokens != ['k2_hw=' + hashlib.sha256(data).hexdigest()]:
        raise ValueError('Missing or changed firmware upgrade assessment')
    return json.loads(data)


def prepare(mount, boot, current, args):
    report = {'hardware': inventory(), 'checks': {}}
    step = 'Printer model and LCD selector'
    try:
        model = model_for(properties(current)['/', 'compatible'])
        selectors = [arg[7:] for arg in args if arg.startswith('lcm_id=')]
        if len(selectors) != 1 or baseline.panel_model(args) != model:
            raise ValueError('Missing or mismatched LCD selector')
        report['hardware'].update(model={'k2-plus': 'F008', 'k2-pro': 'F012'}[model], LCD=selectors[0])
        report['checks'][step] = 'passed'
        step = 'Candidate device tree'
        selected = reserved_tree(candidate_trees(boot)[model], current)
        report['tree'] = hardware_digest(selected)
        report['model'] = model
        report['network'] = [name for name in ('wlan0', 'eth0')
                             if Path('/sys/class/net', name, 'device/driver').is_dir()]
        report['checks'][step] = 'passed'
    except Exception:
        report['checks'][step] = 'failed'
        save(mount, report, 'Blocked before RAM boot')
        raise
    return selected, save(mount, report, 'Awaiting candidate kernel startup')
