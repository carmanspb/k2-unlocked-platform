# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Read-only stock readiness checks and trial progress output."""
import json
import urllib.request

from pair_storage import require


def read_json(path):
    require(not path.is_symlink(), 'Unsafe state file')
    return json.loads(path.read_text())


def idle(package=None):
    port = read_json(package / 'qualification.json').get('moonraker_port', 7125) if package is not None else 7125
    require(type(port) is int and port in (7125, 7126), 'Unqualified local Moonraker status port')
    endpoint = (f'http://127.0.0.1:{port}/printer/objects/query?webhooks=state&print_stats=state&idle_timeout=state'
                '&motion_report=live_velocity,live_extruder_velocity&extruder=target&heater_bed=target'
                '&heater_generic%20chamber_heater=target')
    with urllib.request.urlopen(endpoint, timeout=5) as response:
        value = json.loads(response.read(128 * 1024))['result']['status']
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
