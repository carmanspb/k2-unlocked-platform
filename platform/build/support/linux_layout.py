# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Configure shared Linux boot, networking, and SSH filesystem defaults."""

def enable_services(target, levels):
    for level, services in levels.items():
        folder = target / 'etc/runlevels' / level
        folder.mkdir(parents=True, exist_ok=True)
        for service in services:
            if not (target / 'etc/init.d' / service).is_file():
                raise ValueError('Required packaged OpenRC service missing: ' + service)
            (folder / service).symlink_to('/etc/init.d/' + service)


def configure_wifi_executor(target):
    executor = target / 'usr/libexec/ifupdown-ng/wifi'
    if executor.is_symlink() or not executor.is_file():
        raise ValueError('Missing packaged ifupdown-ng Wi-Fi executor')
    source = executor.read_bytes()
    launch = b'\t\t/sbin/wpa_supplicant $WPA_SUPPLICANT_OPTS\n'
    if source.count(launch) != 1:
        raise ValueError('Unexpected packaged ifupdown-ng supplicant launch')
    # SAVE_CONFIG replaces the credential file using the daemon's umask.
    secured = (b'\t\t# K2 Unlocked: keep saved Wi-Fi credentials private.\n'
               b'\t\t(umask 077; /sbin/wpa_supplicant $WPA_SUPPLICANT_OPTS)\n')
    executor.write_bytes(source.replace(launch, secured))


def configure_linux(target):
    configure_wifi_executor(target)
    (target / 'etc/inittab').write_text(
        '::sysinit:/sbin/openrc sysinit\n::sysinit:/sbin/openrc boot\n'
        '::wait:/sbin/openrc default\n::shutdown:/sbin/openrc shutdown\n')
    levels = {
        'sysinit': ('devfs', 'dmesg', 'mdev', 'hwdrivers'),
        'boot': ('modules', 'sysctl', 'hostname', 'loopback', 'localmount', 'bootmisc', 'syslog', 'klogd'),
        'default': ('networking',),
        'shutdown': ('killprocs', 'mount-ro'),
    }
    enable_services(target, levels)
    (target / 'etc/fstab').write_text(
        '# Shared UDISK partition, independent of the boot slot.\n'
        'PARTLABEL=UDISK /mnt/UDISK ext4 rw,nodev,nosuid,noexec,nofail 0 0\n'
        'tmpfs /tmp tmpfs rw,nosuid,nodev,mode=1777,size=32m 0 0\n'
        'tmpfs /var/log tmpfs rw,nosuid,nodev,noexec,mode=0755,size=8m 0 0\n')
    (target / 'etc/network/interfaces').write_text('auto lo\niface lo inet loopback\n')
    home = target / 'root'
    home.mkdir(exist_ok=True)
    home.chmod(0o700)
    (home / '.profile').write_text('umask 077\n')
    (home / '.profile').chmod(0o644)
    (target / 'mnt/UDISK').mkdir(mode=0o755, parents=True, exist_ok=True)
    (target / 'etc/k2-unlocked').mkdir(exist_ok=True)
    (target / 'etc/conf.d/syslog').write_text('SYSLOGD_OPTS="-t -s 128 -b 2"\n')
