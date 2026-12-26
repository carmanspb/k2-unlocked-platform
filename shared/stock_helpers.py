# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Read-only stock readiness checks and trial progress output."""
import json
import urllib.request

from baseline import moonraker_open
from pair_storage import require


def read_json(path):
    require(not path.is_symlink(), 'Unsafe state file')
    return json.loads(path.read_text())


def query_status(query, port=7125):
    def connect(selected):
        return urllib.request.urlopen(f'http://127.0.0.1:{selected}/printer/objects/query?{query}', timeout=5)

    with moonraker_open(connect, port) as response:
        data = response.read(128 * 1024 + 1)
    require(len(data) <= 128 * 1024, 'Oversized Moonraker status response')
    return json.loads(data)['result']['status']


def idle(package=None):
    port = read_json(package / 'qualification.json').get('moonraker_port', 7125) if package is not None else 7125
    value = query_status('webhooks=state&print_stats=state&idle_timeout=state'
                         '&motion_report=live_velocity,live_extruder_velocity&extruder=target&heater_bed=target'
                         '&heater_generic%20chamber_heater=target', port)
    require(value['webhooks']['state'] == 'ready', 'Printer is not ready')
    require(value['print_stats']['state'] not in ('printing', 'paused'), 'Printer is printing or paused')
    require(value['idle_timeout']['state'] != 'Printing', 'Printer is busy')
    motion = value['motion_report']
    require(all(type(motion.get(name)) in (int, float) and abs(motion[name]) < 0.001
                for name in ('live_velocity', 'live_extruder_velocity')),
            'Printer is moving or motion telemetry is unavailable')
    require(all(value[name]['target'] == 0 for name in
                ('extruder', 'heater_bed', 'heater_generic chamber_heater')), 'A heater target is nonzero')


def trial_progress(message):
    # A closed terminal must not interrupt an active recovery operation.
    try:
        print(message, flush=True)
    except OSError:
        pass
