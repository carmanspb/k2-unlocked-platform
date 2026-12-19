#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Choose the default boot slot for the system already installed there."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import runpy
import stat
import struct
import subprocess
import sys
import tempfile


def installer_tools():
    if 'BUNDLED_INSTALLER_SOURCE' in globals():
        tools = {'__name__': 'k2_installer', '__file__': __file__}
        exec(compile(BUNDLED_INSTALLER_SOURCE, '<k2-install>', 'exec'), tools)
        return tools
    return runpy.run_path(str(Path(__file__).with_name('k2-install.py')))


def slot_file(root, relative):
    path = root / relative
    try:
        resolved = path.resolve(strict=True)
        if resolved == path and resolved.is_file():
            return resolved
    except (OSError, RuntimeError):
        pass
    return None


def build_identity_label(version, revision):
    if (isinstance(version, str) and re.fullmatch(r'[0-9]+(?:\.[0-9]+){2}(?:-(?:alpha|beta|rc)\.[0-9]+)?', version)
            and isinstance(revision, str) and re.fullmatch(r'[0-9a-f]{40}', revision)):
        return f'K2 Unlocked {version}'
    return None


def k2_identity(root, read_private):
    for name in ('k2-build.json', 'etc/k2-unlocked/build.json'):
        path = slot_file(root, name)
        if path is None:
            continue
        try:
            record = json.loads(read_private(path, 4096))
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict):
            continue
        identity = build_identity_label(record.get('platform_version'), record.get('source_revision'))
        if identity:
            return identity
    # The Platform build also records its identity in the regular os-release file.
    release = slot_file(root, 'usr/lib/os-release')
    if release:
        try:
            content = read_private(release, 4096).decode('utf-8')
        except (OSError, ValueError):
            return None
        versions = re.findall(r'^K2_PLATFORM_VERSION="([^"]+)"$', content, re.MULTILINE)
        revisions = re.findall(r'^BUILD_ID="([^"]+)"$', content, re.MULTILINE)
        if len(versions) == len(revisions) == 1:
            return build_identity_label(versions[0], revisions[0])
    return None


@contextmanager
def mounted_root(command, source, filesystem, options):
    destination = Path(tempfile.mkdtemp(prefix='k2-slot-inspect-')).resolve()
    try:
        try:
            command(['mount', '-t', filesystem, '-o', options, str(source), str(destination)])
        except (OSError, ValueError, subprocess.CalledProcessError):
            if destination.is_mount():
                command(['umount', str(destination)])
            yield None
            return
        try:
            yield destination
        finally:
            command(['umount', str(destination)])
    finally:
        if not destination.is_mount():
            destination.rmdir()


def overlay_identity(root, base, read_private):
    init = slot_file(root, 'sbin/init')
    writable = slot_file(root, 'writable.ext4')
    if not init or not writable:
        return 'Unknown'
    try:
        binary = read_private(init, 2 * 1024 * 1024)
        with base.open('rb') as compressed, writable.open('rb') as overlay:
            overlay.seek(1024 + 56)
            if compressed.read(4) != b'hsqs' or overlay.read(2) != b'\x53\xef':
                return 'Unknown'
    except (OSError, ValueError):
        return 'Unknown'
    # Older slot images lack an outer version marker. Match the Platform PID 1
    # binary's overlay paths as well as both filesystem signatures.
    markers = (b'/base.squashfs\0', b'/writable.ext4\0', b'/.k2-slot/dev\0',
               b'lowerdir=/lower,upperdir=/writable/upper,workdir=/writable/work\0')
    if binary.startswith(b'\x7fELF') and all(marker in binary for marker in markers):
        return 'K2 Unlocked'
    return 'Unknown'


def is_unlocked(identity):
    return identity == 'K2 Unlocked' or identity.startswith('K2 Unlocked ')


def root_identity(root, tools, *, inspect_base=False):
    identity = k2_identity(root, tools['read_private'])
    if identity:
        return identity
    if all(slot_file(root, name) for name in ('usr/bin/keybox', 'usr/bin/get_sn_mac.sh')):
        return 'Creality stock'
    base = slot_file(root, 'base.squashfs') if inspect_base else None
    if base:
        with mounted_root(tools['stock_command'], base, 'squashfs', 'loop,ro,nodev,nosuid,noexec') as lower:
            if lower:
                identity = k2_identity(lower, tools['read_private'])
                if identity:
                    return identity
        return overlay_identity(root, base, tools['read_private'])
    return 'Unknown'


def installed_system(slot, running, stock, tools):
    if slot == running:
        root = Path('/')
        identity = root_identity(root, tools)
        # Older CI images expose their slot layout beneath the running overlay.
        outer = root / '.k2-slot'
        if identity == 'Unknown' and not outer.is_symlink() and outer.is_mount():
            base = slot_file(outer, 'base.squashfs')
            if base:
                return overlay_identity(outer, base, tools['read_private'])
        return identity
    storage = tools['storage']
    minor, _ = storage.PAYLOADS['rootfs' + slot]
    name = f'mmcblk0p{minor}'
    device = Path('/dev', name)
    mounted, held = storage.block_usage(stock)
    if f'179:{minor}' in mounted or name in held:
        return 'Unknown'
    try:
        info = device.lstat()
    except OSError:
        return 'Unknown'
    if not stat.S_ISBLK(info.st_mode) or info.st_rdev != os.makedev(179, minor):
        return 'Unknown'
    return inactive_identity(device, tools)


def inactive_identity(device, tools):
    try:
        with device.open('rb') as stream:
            squashfs = stream.read(4) == b'hsqs'
    except OSError:
        return 'Unknown'
    filesystem = 'squashfs' if squashfs else 'ext4'
    options = 'ro,nodev,nosuid,noexec' if squashfs else 'ro,noload,nodev,nosuid,noexec'
    with mounted_root(tools['stock_command'], device, filesystem, options) as root:
        return root_identity(root, tools, inspect_base=not squashfs) if root else 'Unknown'


def choose_slot(boot, config, tools):
    stock = tools['baseline'].Stock()
    snapshot = tools['inventory'](stock, boot, config)
    _, layout = snapshot
    identities = {slot: installed_system(slot, layout['running_slot'], stock, tools) for slot in ('A', 'B')}
    for slot, identity in identities.items():
        status = [label for key, label in (('running_slot', 'Running'), ('normal_slot', 'Default'))
                  if layout[key] == slot]
        print(f'{slot}  {identity:<28} {" · ".join(status)}'.rstrip(), flush=True)
    default = layout['normal_slot']
    alternate = {'A': 'B', 'B': 'A'}[default]
    once = (layout['running_slot'] == default and identities[default] == 'Creality stock'
            and is_unlocked(identities[alternate]))
    choices = 'A/B/1' if once else 'A/B'
    if once:
        print(f'1  Boot K2 Unlocked once (slot {alternate})', flush=True)
    prompt = ('Choose [A/B to set default, 1 to boot once, Enter to cancel]: ' if once else
              'Make which slot the default on the next reboot? [A/B, Enter to cancel]: ')
    try:
        target = input(prompt).strip().upper()
    except (EOFError, KeyboardInterrupt):
        print()
        return None, snapshot
    if target == '1' and once:
        return 'once', snapshot
    if target and target not in ('A', 'B'):
        raise ValueError(f'Choose {choices}')
    return target, snapshot


def switch(boot, config, template, target, tools, *, expected=None):
    stock = tools['baseline'].Stock()
    snapshot = tools['inventory'](stock, boot, config)
    tools['require'](expected is None or snapshot == expected, 'Boot state changed after listing the slots')
    _, layout = snapshot
    default, running = layout['normal_slot'], layout['running_slot']
    if target == 'opposite':
        target = {'A': 'B', 'B': 'A'}[default]
    identity = installed_system(target, running, stock, tools)
    selection = f'slot {target} ({identity})'
    if target == default:
        print(f'The default is already {selection}.', flush=True)
        return
    values, prepared_layout = tools['ready'](stock, boot, config, template)
    tools['require'](prepared_layout == layout and tools['inventory'](stock, boot, config) == (values, layout),
                     'Boot state changed before switching')
    boot['promote'](target, command=tools['stock_command'], config=config, runtime=Path(config).parent)
    print(f'Default firmware saved: {selection}. It will boot on the next restart.', flush=True)


def boot_unlocked_once(boot, config, template, tools, *, expected):
    stock = tools['baseline'].Stock()
    _, layout = expected
    default = layout['normal_slot']
    target = {'A': 'B', 'B': 'A'}[default]
    default_label = f'slot {default} (Creality stock)'
    try:
        confirm = input(f'Boot K2 Unlocked once from slot {target}? '
                        f'The default stays {default_label}. Reboot now [y/N]: ')
    except (EOFError, KeyboardInterrupt):
        print()
        return
    if confirm.strip().lower() != 'y':
        return
    with tools['installation_files'].update_guard(tools['UDISK']):
        require = tools['require']
        require(tools['inventory'](stock, boot, config) == expected and layout['running_slot'] == default,
                'Boot state changed after listing the slots')
        require(installed_system(default, default, stock, tools) == 'Creality stock' and
                is_unlocked(installed_system(target, default, stock, tools)),
                'Expected Creality stock and an identifiable K2 Unlocked slot')
        tools['verify_install_origin'](layout, boot, once=True)
        tools['idle']()
        values, prepared_layout = tools['ready'](stock, boot, config, template)
        require(prepared_layout == layout and tools['inventory'](stock, boot, config) == (values, layout),
                'Boot state changed while reconciling the previous trial')
        boot['one_shot_route'](values, target, 'developer', template, stock_run=True)
        tools['create_trial_state']()
        tools['arm_boot_once'](boot, config, template, target, values)
        os.sync()
        print(f'Rebooting into K2 Unlocked once from slot {target}. '
              f'The default stays {default_label}.', flush=True)
        tools['stock_command'](['reboot'])


def offer_reboot(tools):
    print('\n1. Reboot now\n2. Reboot later', flush=True)
    try:
        while True:
            answer = input('Choose [1/2]: ').strip()
            if answer in ('1', '2'):
                break
            print('Choose 1 or 2.', flush=True)
    except (EOFError, KeyboardInterrupt):
        print('\nDefault firmware saved. Exited without rebooting.', flush=True)
        return
    if answer == '2':
        print('Default firmware saved. Reboot when ready.', flush=True)
        return
    # Recheck immediately before reboot: a print may have started at the prompt.
    if not Path('/etc/k2-unlocked/minimal-linux').is_file():
        tools['idle']()
    print('Rebooting into the selected default firmware.', flush=True)
    tools['stock_command'](['reboot'])


def firmware_selection(boot, config, tools, requested):
    """Resolve stable firmware names under the boot lock. Never consume a trial or reboot."""
    stock = tools['baseline'].Stock()
    snapshot = tools['inventory'](stock, boot, config)
    values, layout = snapshot
    require = tools['require']
    require(values.get('boot_fastboot') == boot['STOCK_FASTBOOT'] and
            not any(key in values for key in boot['STOCK_RUN_KEYS']) and
            not os.path.lexists(tools['STATE'] / 'boot-intent.json'),
            'Resolve the one-time boot request first')
    running = layout['running_slot']
    identities = {}
    for slot in ('A', 'B'):
        name = installed_system(slot, running, stock, tools)
        if is_unlocked(name):
            identities[slot] = 'unlocked'
        elif name == 'Creality stock':
            identities[slot] = 'creality'
    require(set(identities.values()) == {'unlocked', 'creality'},
            'Expected one K2 Unlocked slot and one Creality slot')
    default = layout['normal_slot']
    if requested and requested != identities[default]:
        target = next(slot for slot, name in identities.items() if name == requested)
        tools['idle']()
        require(tools['inventory'](stock, boot, config) == snapshot,
                'Boot state changed before switching')
        boot['promote'](target, command=tools['stock_command'], config=config)
        _, confirmed = tools['inventory'](stock, boot, config)
        require(confirmed == dict(layout, normal_slot=target), 'Boot selection was not confirmed')
        default = target
    return {'id': identities[default], 'running': identities[running]}


def main():
    parser = argparse.ArgumentParser(description='Choose the default boot slot for the system already installed there.')
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument('--slot', type=str.upper, choices=('A', 'B'), help='Make slot A or B the default')
    selection.add_argument('--opposite', action='store_true', help='Make the opposite of the current default the new default')
    selection.add_argument('--firmware', choices=('get', 'unlocked', 'creality'),
                           help='Read or save the default firmware as JSON without rebooting')
    args = parser.parse_args()
    target = args.slot or ('opposite' if args.opposite else None)
    if not args.firmware and target is None:
        if not sys.stdin.isatty():
            parser.print_help()
            return
        print('Checking firmware slots and boot status...', flush=True)
    try:
        tools = installer_tools()
        with tools['boot_session']() as (boot, config, template):
            if args.firmware:
                requested = None if args.firmware == 'get' else args.firmware
                with tools['installation_files'].update_guard(tools['UDISK']):
                    print(json.dumps(firmware_selection(boot, config, tools, requested)))
                return
            if target:
                switch(boot, config, template, target, tools)
            else:
                target, snapshot = choose_slot(boot, config, tools)
                if target == 'once':
                    boot_unlocked_once(boot, config, template, tools, expected=snapshot)
                    return
                if target:
                    switch(boot, config, template, target, tools, expected=snapshot)
            if target and sys.stdin.isatty():
                offer_reboot(tools)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, struct.error) as error:
        parser.exit(1, f'Slot switch stopped: {error}\n')


if __name__ == '__main__':
    main()
