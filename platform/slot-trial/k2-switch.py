#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Choose the default boot slot for the system already installed there."""
import argparse
from pathlib import Path
import runpy
import struct
import subprocess


def installer_tools():
    if 'BUNDLED_INSTALLER_SOURCE' in globals():
        tools = {'__name__': 'k2_installer', '__file__': __file__}
        exec(compile(BUNDLED_INSTALLER_SOURCE, '<k2-install>', 'exec'), tools)
        return tools
    return runpy.run_path(str(Path(__file__).with_name('k2-install.py')))


def switch(boot, config, template, target, tools):
    stock = tools['baseline'].Stock()
    _, layout = tools['inventory'](stock, boot, config)
    default, running = layout['normal_slot'], layout['running_slot']
    if target == 'opposite':
        target = {'A': 'B', 'B': 'A'}[default]
    print(f'Running slot: {running}. Current default: {default}. Requested default: {target}.', flush=True)
    if target == default:
        print(f'Slot {target} is already the default.', flush=True)
        return
    values, prepared_layout = tools['ready'](stock, boot, config, template)
    tools['require'](prepared_layout == layout and tools['inventory'](stock, boot, config) == (values, layout),
                     'Boot state changed before switching')
    boot['promote'](target, command=tools['stock_command'], config=config)
    print(f'Default boot slot: {target}. Reboot when ready.', flush=True)


def main():
    parser = argparse.ArgumentParser(description='Choose the default boot slot for the system already installed there.')
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--slot', type=str.upper, choices=('A', 'B'), help='Make slot A or B the default')
    selection.add_argument('--opposite', action='store_true', help='Make the opposite of the current default the new default')
    args = parser.parse_args()
    if not (args.slot or args.opposite):
        parser.print_help()
        return
    try:
        tools = installer_tools()
        with tools['boot_session']() as (boot, config, template):
            switch(boot, config, template, args.slot or 'opposite', tools)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, struct.error) as error:
        parser.exit(1, f'Slot switch stopped: {error}\n')


if __name__ == '__main__':
    main()
