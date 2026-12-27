#!/usr/bin/env python3
"""Measure camera USB activity without opening video devices or changing settings."""
import argparse
import gzip
import json
from pathlib import Path
import time


def cpu_accounting(root):
    try:
        with gzip.open(root / 'proc/config.gz', 'rt') as stream:
            config = set(stream.read().splitlines())
    except OSError:
        return {'irq_time_accounting': None, 'virtual_cpu_accounting': None,
                'note': 'Kernel configuration unavailable; verify CPU accounting before comparing percentages.'}
    irq = 'CONFIG_IRQ_TIME_ACCOUNTING=y' in config
    virtual = bool(config & {'CONFIG_VIRT_CPU_ACCOUNTING_GEN=y', 'CONFIG_VIRT_CPU_ACCOUNTING_NATIVE=y'})
    result = {'irq_time_accounting': irq, 'virtual_cpu_accounting': virtual}
    if not irq and not virtual:
        result['note'] = ('Tick-based CPU percentages can undercount periodic USB work. '
                          'Validate CPU cost independently when changing interrupt coalescing.')
    return result


def cpu_counters(text):
    result = {}
    for line in text.splitlines():
        fields = line.split()
        if fields and fields[0].startswith('cpu') and fields[0][3:].isdigit():
            # Guest counters are already included in user/nice.
            result[fields[0]] = [int(value) for value in fields[1:9]]
    return result


def vector_counters(text, name):
    for line in text.splitlines():
        fields = line.split()
        if fields and fields[0] == name + ':':
            values = []
            for field in fields[1:]:
                if not field.isdigit():
                    break
                values.append(int(field))
            return values
    raise ValueError('Counter not available: ' + name)


def uvc_counters(text):
    result = {}
    for line in text.splitlines():
        key, _, value = line.partition(':')
        if key in ('frames', 'packets', 'empty', 'errors', 'invalid'):
            result[key] = int(value.strip())
    if len(result) != 5:
        raise ValueError('Incomplete UVC statistics')
    return result


def camera_paths(root):
    devices = root / 'sys/bus/usb/devices'
    matches = []
    for device in devices.iterdir():
        # USB bus numbers can change across boots. Only inspect the direct socket.
        if '4101000.usb' not in device.resolve().parts or not (device / 'idVendor').is_file():
            continue
        if (device / 'devpath').read_text().strip() != '1' or (device / 'speed').read_text().strip() != '480':
            continue
        if any(driver.resolve().name == 'uvcvideo' for driver in device.glob('*:*/driver')):
            matches.append(device)
    if len(matches) != 1:
        raise ValueError('Expected exactly one high-speed UVC camera on the direct chamber port')
    device = matches[0]
    bus = int((device / 'busnum').read_text())
    number = int((device / 'devnum').read_text())
    stats = list((root / 'sys/kernel/debug/usb/uvcvideo').glob(f'{bus}-{number}-*/stats'))
    if len(stats) != 1:
        raise ValueError('Expected one readable camera UVC statistics file; debugfs must already be mounted')
    return device, stats[0], f'ehci_hcd:usb{bus}'


def snapshot(root, device, stats, controller):
    interrupts = (root / 'proc/interrupts').read_text()
    lines = [line for line in interrupts.splitlines() if controller in line.split()]
    if len(lines) != 1:
        raise ValueError('Expected one interrupt counter for ' + controller)
    irq = lines[0].split(':', 1)[0].strip()
    return {
        'time': time.monotonic(),
        'cpu': cpu_counters((root / 'proc/stat').read_text()),
        'irq': vector_counters(lines[0], irq),
        'tasklets': vector_counters((root / 'proc/softirqs').read_text(), 'TASKLET'),
        'urbs': int((device / 'urbnum').read_text()),
        'uvc': uvc_counters(stats.read_text()),
    }


def differences(before, after):
    values = [b - a for a, b in zip(before, after)]
    if len(before) != len(after) or any(value < 0 for value in values):
        raise ValueError('Counters reset or CPU topology changed during measurement')
    return values


def summarize(before, after):
    seconds = after['time'] - before['time']
    if seconds <= 0 or before['cpu'].keys() != after['cpu'].keys():
        raise ValueError('Invalid measurement interval or changed CPU topology')
    cpus = {}
    for name in before['cpu']:
        ticks = differences(before['cpu'][name], after['cpu'][name])
        total = sum(ticks)
        if not total:
            raise ValueError('No CPU accounting ticks in interval')
        cpus[name] = {'busy_percent': 100 * (total - ticks[3] - ticks[4]) / total,
                      'softirq_percent': 100 * ticks[6] / total}
    keys = ('frames', 'packets', 'empty', 'errors', 'invalid')
    delta = dict(zip(keys, differences([before['uvc'][k] for k in keys],
                                      [after['uvc'][k] for k in keys])))
    urbs = differences([before['urbs']], [after['urbs']])[0]
    return {
        'seconds': seconds, 'cpu': cpus, 'uvc_delta': delta,
        'frames_per_second': delta['frames'] / seconds,
        'header_only_percent': 100 * delta['empty'] / delta['packets'] if delta['packets'] else None,
        'urb_submissions_per_second': urbs / seconds,
        'irq_per_second_by_cpu': [n / seconds for n in differences(before['irq'], after['irq'])],
        'tasklets_per_second_by_cpu': [n / seconds for n in differences(before['tasklets'], after['tasklets'])],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=int, default=30, choices=range(1, 301), metavar='1..300')
    args = parser.parse_args()
    root = Path('/')
    try:
        device, stats, controller = camera_paths(root)
        before = snapshot(root, device, stats, controller)
        time.sleep(args.seconds)
        result = summarize(before, snapshot(root, device, stats, controller))
        result.update(kernel=(root / 'proc/sys/kernel/osrelease').read_text().strip(),
                      controller=controller,
                      camera_id=':'.join((device / key).read_text().strip() for key in ('idVendor', 'idProduct')),
                      camera_revision=(device / 'bcdDevice').read_text().strip(),
                      cpu_accounting=cpu_accounting(root),
                      ehci_log2_irq_thresh=(root / 'sys/module/ehci_hcd/parameters/log2_irq_thresh').read_text().strip())
        print(json.dumps(result, indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f'Camera measurement unavailable: {error}\n')


if __name__ == '__main__':
    main()
