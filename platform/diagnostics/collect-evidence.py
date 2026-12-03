#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Print a bounded local snapshot from a running base image."""
# SPDX-License-Identifier: GPL-2.0-only
from itertools import islice
import json
import os
from pathlib import Path

PROCESS_LIMIT = 128
DEVICE_LIMIT = 128
TEXT_LIMIT = 8192

PROC_FILES = (
    'loadavg', 'stat', 'meminfo', 'self/mountinfo',
    'net/route', 'net/ipv6_route', 'net/dev',
)
DEVICE_PATHS = (
    'sys/class/net', 'sys/class/block', 'sys/class/tty',
    'sys/class/video4linux', 'sys/bus/usb/devices',
)
STATUS_FIELDS = ('Name:', 'State:', 'PPid:', 'Uid:', 'VmRSS:', 'Threads:')


def read_text(path, limit=TEXT_LIMIT):
    try:
        with path.open('rb') as stream:
            data = stream.read(limit + 1)
    except OSError as error:
        return {'errno': error.errno}
    return {'text': data[:limit].decode('utf-8', 'replace'), 'truncated': len(data) > limit}


def entries(path, limit=DEVICE_LIMIT):
    try:
        with os.scandir(path) as directory:
            names = [entry.name for entry in islice(directory, limit + 1)]
    except OSError as error:
        return {'errno': error.errno}
    return {'names': sorted(names[:limit]), 'truncated': len(names) > limit}


def processes(proc):
    try:
        with os.scandir(proc) as directory:
            pids = list(islice((entry.name for entry in directory if entry.name.isdecimal()),
                              PROCESS_LIMIT + 1))
    except OSError as error:
        return {'errno': error.errno}
    result = {}
    for pid in sorted(pids[:PROCESS_LIMIT], key=int):
        status = read_text(proc / pid / 'status', 2048)
        if 'text' in status:
            status['text'] = '\n'.join(line for line in status['text'].splitlines()
                                       if line.startswith(STATUS_FIELDS))
        result[pid] = status
    return {'entries': result, 'truncated': len(pids) > PROCESS_LIMIT}


def temperatures(root):
    thermal = root / 'sys/class/thermal'
    try:
        with os.scandir(thermal) as directory:
            zones = list(islice((entry.name for entry in directory
                                 if entry.name.startswith('thermal_zone')), 33))
    except OSError as error:
        return {'errno': error.errno}
    readings = {
        zone: {field: read_text(thermal / zone / field, 128) for field in ('type', 'temp')}
        for zone in sorted(zones[:32])
    }
    return {'entries': readings, 'truncated': len(zones) > 32}


def collect(root):
    return {
        'processes': processes(root / 'proc'),
        'proc': {name: read_text(root / 'proc' / name) for name in PROC_FILES},
        'devices': {name: entries(root / name) for name in DEVICE_PATHS},
        'temperatures': temperatures(root),
        'software_readbacks': {
            'regulators': read_text(root / 'sys/kernel/debug/regulator/regulator_summary'),
            'clocks': read_text(root / 'sys/kernel/debug/clk/clk_summary'),
        },
    }


if __name__ == '__main__':
    print(json.dumps(collect(Path('/')), sort_keys=True))
