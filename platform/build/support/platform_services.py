# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Install the K2 Unlocked services and filesystem layout."""
from pathlib import Path
import shutil
import struct
import subprocess
from PIL import Image

from rootfs_layers import ROOT, digest
from rootfs_tree import RUNTIME_PREFIX
from linux_layout import enable_services
from installer_bundle import MODULES, cleanup_source, switch_source

BOOT_ENV_CONFIG = b'/dev/mmcblk0p2 0x0 0x20000\n/dev/mmcblk0p3 0x0 0x20000\n'

SWITCH_SOURCES = (
    ROOT / 'platform/build/support/installer_bundle.py',
    ROOT / 'platform/slot-trial/k2-install.py',
    ROOT / 'platform/slot-trial/k2-switch.py',
    ROOT / 'platform/slot-trial/k2-cleanup.py',
    ROOT / 'compatibility-check/runtime/stock-boot-template',
    *(ROOT / name for name in MODULES),
)

BOOT_SOURCES = (
    ROOT / 'shared/pair_storage.py',
    ROOT / 'shared/pair_transaction.py',
)
FIRMWARE_ONLY_HELPERS = ('boot-selection', 'provision-settings')
EARLY_SPLASH = ROOT / 'platform/rootfs/profiles/system/native/early-splash.c'
EARLY_SPLASH_SERVICE = ROOT / 'platform/rootfs/profiles/system/openrc/k2-early-splash'
EARLY_SPLASH_HANDOFF = ROOT / 'platform/rootfs/profiles/system/openrc/k2-early-splash-handoff'
SPLASH_GIF = ROOT / 'platform/rootfs/profiles/system/assets/boot-splash.gif'


def firmware_only_paths():
    return {
        *(f'usr/libexec/k2-unlocked/{name}' for name in (*FIRMWARE_ONLY_HELPERS, 'state-check')),
        *(f'usr/libexec/k2-unlocked/{source.name}' for source in BOOT_SOURCES),
        'etc/k2-unlocked/fw_env.config',
        'etc/k2-unlocked/default-root.sha512',
    }


def source_inputs():
    return (
        Path(__file__).resolve(), *BOOT_SOURCES, *SWITCH_SOURCES,
        ROOT / 'platform/rootfs/profiles/system/native/state-check.c',
        EARLY_SPLASH, EARLY_SPLASH_SERVICE, EARLY_SPLASH_HANDOFF, SPLASH_GIF,
        *(ROOT / 'platform/update' / name for name in FIRMWARE_ONLY_HELPERS),
    )


def configure_login_banner(target):
    title = (
        '██   ██ ██████          ██    ██ ███    ██ ██       ██████   ██████ ██   ██ ███████ ██████',
        '██  ██       ██         ██    ██ ████   ██ ██      ██    ██ ██      ██  ██  ██      ██   ██',
        '█████    █████          ██    ██ ██ ██  ██ ██      ██    ██ ██      █████   █████   ██   ██',
        '██  ██  ██              ██    ██ ██  ██ ██ ██      ██    ██ ██      ██  ██  ██      ██   ██',
        '██   ██ ███████          ██████  ██   ████ ███████  ██████   ██████ ██   ██ ███████ ██████',
    )
    width = max(map(len, title))
    slogan = 'Fully open • Tuned for Efficiency • Community driven'
    divider = ('─' * (width * 3 // 4)).center(width).rstrip()
    guides = 'Guides: https://k2unlocked.org/'
    (target / 'etc/motd').write_text(
        '\n\x1b[1;36m' + '\n'.join(title) + '\x1b[0m\n\n'
        + ' ' * ((width - len(slogan)) // 2) + '\x1b[1;97m' + slogan + '\x1b[0m\n'
        + divider + '\n\n',
        encoding='utf-8',
    )
    profile = target / 'etc/profile.d'
    profile.mkdir(exist_ok=True)
    (profile / '50-k2-login.sh').write_text(
        'case $- in\n'
        '    *i*)\n'
        "        PS1='\\u@\\h:\\w\\$ '\n"
        '        (\n'
        '        alpine="Based on Alpine Linux $(cat /etc/alpine-release)"\n'
        '        kernel="Linux kernel $(uname -r)"\n'
        f'        padding=$(({width} - ${{#alpine}} - ${{#kernel}} - 5))\n'
        '        [ "$padding" -gt 0 ] || padding=0\n'
        '        printf "%*s%s  •  %s\\n\\n" "$((padding / 2))" "" "$alpine" "$kernel"\n'
        f'        printf "%s\\n\\n" "{guides.center(width).rstrip()}"\n'
        '    ) ;;\n'
        'esac\n',
        encoding='utf-8',
    )


def configure_platform(target):
    password = target / 'etc/k2-unlocked/default-root.sha512'
    password.write_text('$6$K2DeveloperBase$Uu9Kqfu3Lg5gJO0PSBLelHQ3zPaq4yDPJ/QbBwHUY8I6Vpk/AZDt2rVqTuw6XwYnz/S90.SXqzsd2Wbh4Z24V1\n')
    password.chmod(0o600)
    (target / 'etc/modprobe.d').mkdir(exist_ok=True)
    (target / 'etc/modprobe.d/k2-radio.conf').write_text(
        '# Activate board firmware, calibration and identity before explicit module load.\n'
        'blacklist brcmfmac\n')
    (target / 'etc/k2-unlocked/no-authorized-keys').mkdir(mode=0o555, exist_ok=True)
    service = target / 'etc/init.d/k2-early-splash'
    service.write_bytes(EARLY_SPLASH_SERVICE.read_bytes())
    service.chmod(0o755)
    handoff = target / 'etc/init.d/k2-early-splash-handoff'
    handoff.write_bytes(EARLY_SPLASH_HANDOFF.read_bytes())
    handoff.chmod(0o755)
    enable_services(target, {'sysinit': ('k2-early-splash',)})
    enable_services(target, {'boot': ('k2-early-splash-handoff',)})
    enable_services(target, {'default': ('chronyd',)})
    nginx_temp = target / 'etc/nginx/http.d/00-k2-scratch.conf'
    nginx_temp.write_text(''.join(
        f'{name}_temp_path /mnt/UDISK/.k2-unlocked/scratch/nginx/{name};\n'
        for name in ('client_body', 'fastcgi', 'proxy', 'scgi', 'uwsgi')
    ))
    (target / 'etc/hostname').write_text('k2-unlocked\n')
    configure_login_banner(target)
    home = target / 'root'
    (home / 'printer_data').symlink_to('/mnt/UDISK/.k2-unlocked/printer_data')
    for prefix, names in (
        (RUNTIME_PREFIX, ('klipper', 'moonraker', 'touchscreen', 'camera', 'creality-bridge')),
        ('var/www', ('fluidd', 'mainsail')),
    ):
        directory = target / prefix
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(0o755)
        for name in names:
            application = directory / name
            application.mkdir()
            application.chmod(0o755)
            (home / name).symlink_to('/' + (Path(prefix) / name).as_posix())
    (target / 'etc/k2-unlocked/image-profile').write_text('system\n')
    (target / 'etc/k2-unlocked/defaults').mkdir(mode=0o755)


def write_early_splash_frame(target):
    with Image.open(SPLASH_GIF) as animation:
        if animation.size != (800, 480) or animation.n_frames != 80:
            raise ValueError('Unexpected boot splash animation')
        animation.seek(0)
        frame = animation.convert('RGB').tobytes()
        bar = bytearray()
        for index in range(animation.n_frames):
            animation.seek(index)
            bar.extend(animation.convert('RGB').crop((97, 384, 702, 393)).tobytes())
    artwork = target / 'usr/share/k2-unlocked/early-splash.rgb'
    artwork.parent.mkdir(parents=True, exist_ok=True)
    artwork.write_bytes(frame)
    (artwork.parent / 'early-splash-bar.rgb').write_bytes(bar)


def install_helpers(target, compiler):
    executable = shutil.which(str(compiler))
    if executable is None:
        raise ValueError('Provide an ARM musl cross compiler with --cc')
    machine = subprocess.check_output([executable, '-dumpmachine'], text=True, timeout=10).strip()
    if not machine.startswith('arm') or '-linux-musl' not in machine:
        raise ValueError('The storage checker requires an ARM Linux musl toolchain')
    version = subprocess.check_output([executable, '--version'], text=True, timeout=10).splitlines()[0]
    if '/home/' in version or '/Users/' in version or str(ROOT) in version:
        raise ValueError('Compiler version contains a developer-PC path')
    destination = target / 'usr/libexec/k2-unlocked'
    destination.mkdir(parents=True, exist_ok=True)
    source = ROOT / 'platform/rootfs/profiles/system/native/state-check.c'
    helper = destination / 'state-check'
    subprocess.run([executable, '-static', '-O2', '-std=c11', '-Wall', '-Wextra', '-Werror',
                    '-ffile-prefix-map=' + str(ROOT) + '=.', str(source), '-o', str(helper)],
                   check=True, timeout=120)
    data = helper.read_bytes()
    if len(data) < 52 or data[:6] != b'\x7fELF\x01\x01' or struct.unpack_from('<H', data, 18)[0] != 40:
        raise ValueError('Storage checker must be an ARM32 executable')
    early = destination / 'early-splash'
    subprocess.run([executable, '-static', '-O2', '-std=c11', '-Wall', '-Wextra', '-Werror',
                    '-ffile-prefix-map=' + str(ROOT) + '=.', str(EARLY_SPLASH), '-o', str(early)],
                   check=True, timeout=120)
    data = early.read_bytes()
    if len(data) < 52 or data[:6] != b'\x7fELF\x01\x01' or struct.unpack_from('<H', data, 18)[0] != 40:
        raise ValueError('Early splash must be an ARM32 executable')
    write_early_splash_frame(target)
    for name in FIRMWARE_ONLY_HELPERS:
        shutil.copyfile(ROOT / 'platform/update' / name, destination / name)
        (destination / name).chmod(0o644 if name.endswith('.py') else 0o755)
    for source in BOOT_SOURCES:
        shutil.copyfile(source, destination / source.name)
        (destination / source.name).chmod(0o644)
    switcher = target / 'usr/bin/k2-switch'
    switcher.write_text('#!/usr/bin/python3\n' + switch_source())
    switcher.chmod(0o755)
    cleanup = destination / 'k2-cleanup.py'
    cleanup.write_text(cleanup_source())
    cleanup.chmod(0o644)
    (target / 'etc/k2-unlocked/fw_env.config').write_bytes(BOOT_ENV_CONFIG)
    return {'target': machine, 'version': version, 'driver_sha256': digest(Path(executable).resolve())}


