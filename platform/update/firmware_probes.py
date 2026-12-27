"""Evaluate the candidate in RAM before the existing install transaction."""
from pathlib import Path
import subprocess
import time

import firmware_validation as validation


def probe(command, timeout):
    try:
        return subprocess.check_output(command, stderr=subprocess.DEVNULL,
                                       timeout=timeout).decode(errors='replace').splitlines()
    except (OSError, subprocess.SubprocessError):
        return []


def wait_for(test, seconds):
    for _ in range(seconds):
        if test():
            return True
        time.sleep(1)
    return test()


def result(report, mount, key, passed, required=True):
    status = 'passed' if passed else ('failed' if required else 'warning')
    report['checks'][key] = status
    blocked = required and not passed
    validation.save(mount, report, 'Blocked before installation' if blocked else 'Checking candidate hardware')
    if blocked:
        raise ValueError('Hardware regression: ' + key)


def validate(report, mount, model):
    import shared_transaction as trial
    tree = Path('/sys/firmware/fdt').read_bytes()
    result(report, mount, 'Running device tree',
           model == report['model'] and validation.hardware_digest(tree) == report['tree'])
    request = {'mode': 'compatibility-' + model, 'panel': report['hardware']['LCD']}
    panel = trial.check_panel(request, probe(['/bin/busybox', 'dmesg'], 3), {})
    result(report, mount, 'LCD initialization', panel == 'passed')
    touch = wait_for(lambda: probe(['/bin/sh', '/installer/probes', 'touch'], 2) == ['found'], 5)
    result(report, mount, 'Direct multitouch input', touch)
    for interface in report['network']:
        driver = Path('/sys/class/net', interface, 'device/driver')
        result(report, mount, interface + ' driver bound', wait_for(driver.is_dir, 30))
    lines = probe(['/bin/sh', '/installer/probes', model], 16)
    capture = trial.chamber_capture(model, lines, {})
    result(report, mount, 'Chamber camera capture', capture == 'passed', required=False)
    report['candidate'] = validation.inventory()
    if 'v32e6p9221' in report['hardware']['USB'].lower():
        result(report, mount, 'Nozzle camera detected',
               'v32e6p9221' in report['candidate']['USB'].lower(), required=False)
    validation.save(mount, report, 'Hardware checks completed, installation pending')
