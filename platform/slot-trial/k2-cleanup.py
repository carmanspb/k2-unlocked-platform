#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Remove completed manual-installation downloads without changing installed firmware."""
import argparse
import os
from pathlib import Path
import runpy
import subprocess


def installer_tools():
    if 'BUNDLED_INSTALLER_SOURCE' in globals():
        tools = {'__name__': 'k2_installer', '__file__': __file__}
        exec(compile(BUNDLED_INSTALLER_SOURCE, '<k2-install>', 'exec'), tools)
        return tools
    return runpy.run_path(str(Path(__file__).with_name('k2-install.py')))


def reconcile_trial(tools, boot, config, template):
    if tools['STATE'].exists() or tools['STATE'].is_symlink():
        tools['cleanup'](boot, config, template)
    values, _ = tools['inventory'](tools['baseline'].Stock(), boot, config)
    tools['require'](values.get('boot_fastboot') == boot['STOCK_FASTBOOT'] and
                     not any(key in values for key in boot['STOCK_RUN_KEYS']),
                     'Temporary boot recovery is still pending')


def main():
    parser = argparse.ArgumentParser(description='Remove completed manual-installation downloads without changing installed firmware.')
    parser.add_argument('--discard-trial', action='store_true', help='Discard installation downloads after returning to the original default firmware')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        tools = installer_tools()
        stock = tools['baseline'].Stock()
        with tools['boot_session']() as (boot, config, template):
            _, layout = tools['inventory'](stock, boot, config)
            os.chdir('/')
            tools['installation_files'].cleanup(
                tools['UDISK'], layout, stock.read('/proc/cmdline'), os.uname().release,
                discard=args.discard_trial, clear_trial=lambda: reconcile_trial(tools, boot, config, template))
        print('Installation files removed. Installed firmware, settings, and switching tools were kept.')
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, 'Installation cleanup stopped: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
