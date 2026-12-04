# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Install the K2 Unlocked services and filesystem layout."""
from pathlib import Path
import shutil
import struct
import subprocess

from rootfs_layers import ROOT, digest
from rootfs_tree import RUNTIME_PREFIX
from linux_layout import enable_services

UPDATE_BOOT_SOURCES = (
    ROOT / 'platform/update/update_boot.py',
    ROOT / 'platform/update/update_prepare.py',
    ROOT / 'platform/update/update_report.py',
    ROOT / 'platform/update/update_release.py',
    ROOT / 'platform/update/update_socket.py',
    ROOT / 'platform/update/update_download.py',
    ROOT / 'platform/update/maintenance_storage.py',
    ROOT / 'shared/pair_storage.py',
    ROOT / 'shared/pair_transaction.py',
)

FIRMWARE_ONLY_SERVICES = ('k2-startup-checker', 'k2-boot-confirm', 'k2-firmware-update')
FIRMWARE_ONLY_HELPERS = ('boot-confirm', 'boot-selection', 'firmware-update',
                         'trial_confirmation.py', 'moonraker_local.py')


def firmware_only_paths():
    return {
        *(f'etc/init.d/{name}' for name in FIRMWARE_ONLY_SERVICES),
        *(f'etc/runlevels/default/{name}' for name in FIRMWARE_ONLY_SERVICES),
        *(f'usr/libexec/k2-unlocked/{name}' for name in FIRMWARE_ONLY_HELPERS),
        *(f'usr/libexec/k2-unlocked/{source.name}' for source in UPDATE_BOOT_SOURCES),
        'etc/k2-unlocked/fw_env.config',
    }


def source_inputs():
    return (
        Path(__file__).resolve(), *UPDATE_BOOT_SOURCES,
        ROOT / 'platform/rootfs/profiles/system/native/state-check.c',
        ROOT / 'platform/rootfs/profiles/system/assets/boot-splash.gif',
        *sorted((ROOT / 'platform/services/openrc').iterdir()),
        *sorted(path for path in (ROOT / 'platform/services/platform').iterdir() if path.is_file()),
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
    for source in sorted((ROOT / 'platform/services/openrc').iterdir()):
        shutil.copyfile(source, target / 'etc/init.d' / source.name)
        (target / 'etc/init.d' / source.name).chmod(0o755)
    enable_services(target, {
        'boot': ('k2-boot-splash',),
        'default': ('k2-storage', 'k2-startup-checker', 'k2-ssh', 'chronyd', 'k2-boot-splash-finish'),
    })
    splash = target / 'usr/libexec/k2-unlocked/boot-splash'
    splash.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / 'platform/services/platform/boot-splash', splash)
    splash.chmod(0o755)
    asset = target / 'usr/share/k2-unlocked/boot-splash.gif'
    asset.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / 'platform/rootfs/profiles/system/assets/boot-splash.gif', asset)
    nginx_temp = target / 'etc/nginx/http.d/00-k2-scratch.conf'
    nginx_temp.write_text(''.join(
        f'{name}_temp_path /mnt/UDISK/.k2-unlocked/scratch/nginx/{name};\n'
        for name in ('client_body', 'fastcgi', 'proxy', 'scgi', 'uwsgi')
    ))
    with (target / 'etc/conf.d/nginx').open('a') as nginx_openrc:
        nginx_openrc.write('\nrc_need="k2-storage"\n')
    (target / 'etc/hostname').write_text('k2-unlocked\n')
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
    guides = 'Guides: [link coming soon]'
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
    (target / 'etc/conf.d/networking').write_text(
        'rc_need="k2-storage"\ncfgfile="/run/k2-unlocked/interfaces"\n')
    (target / 'etc/conf.d/wpa_supplicant').write_text(
        'rc_need="k2-storage"\nwpa_supplicant_conf="/run/k2-unlocked/wpa_supplicant.conf"\n')
    (target / 'etc/conf.d/chronyd').write_text(
        'rc_need="k2-storage"\ncfgfile="/run/k2-unlocked/chrony.conf"\nFAST_STARTUP=yes\n')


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
    for name in ('ssh-prepare', 'storage-prepare', 'prepare-application-storage',
                 'provision-settings', *FIRMWARE_ONLY_HELPERS):
        shutil.copyfile(ROOT / 'platform/services/platform' / name, destination / name)
        (destination / name).chmod(0o644 if name.endswith('.py') else 0o755)
    for source in UPDATE_BOOT_SOURCES:
        shutil.copyfile(source, destination / source.name)
        (destination / source.name).chmod(0o644)
    (target / 'etc/k2-unlocked/fw_env.config').write_text(
        '/dev/mmcblk0p2 0x0 0x20000\n/dev/mmcblk0p3 0x0 0x20000\n')
    return {'target': machine, 'version': version, 'driver_sha256': digest(Path(executable).resolve())}


