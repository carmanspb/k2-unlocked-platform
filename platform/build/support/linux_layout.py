# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Configure shared Linux boot, networking, and SSH filesystem defaults."""

from pathlib import Path
import re

NETWORK_READY_HOOK = Path(__file__).resolve().parents[2] / 'rootfs/profiles/system/network/k2-network-ready'

WIFI_READY_HOOK = Path(__file__).resolve().parents[2] / 'rootfs/profiles/system/network/k2-wifi-ready'
ETHERNET_DHCP = Path(__file__).resolve().parents[2] / 'rootfs/profiles/system/network/k2-ethernet-dhcp'
VIDEO_DEVICE_HOOK = Path(__file__).resolve().parents[2] / 'rootfs/profiles/system/devices/k2-video-device'
BEEPER_DEVICE_HOOK = Path(__file__).resolve().parents[2] / 'rootfs/profiles/system/devices/k2-beeper-device'
SERIAL_DEVICE_HOOK = Path(__file__).resolve().parents[2] / 'rootfs/profiles/system/devices/k2-serial-device'


def configure_video_devices(target):
    config = target / 'etc/mdev.conf'
    if config.is_symlink() or not config.is_file():
        raise ValueError('Missing packaged mdev configuration')
    source = config.read_text()
    marker = 'video[0-9]+\troot:video 0660 >v4l/\n'
    if source.count(marker) != 1:
        raise ValueError('Unexpected packaged mdev video rule')
    config.write_text(source.replace(marker,
        '-video[0-9]+\troot:video 0660 */usr/libexec/k2-unlocked/video-device\n' + marker))
    hook = target / 'usr/libexec/k2-unlocked/video-device'
    hook.parent.mkdir(parents=True, exist_ok=True)
    if hook.is_symlink():
        raise ValueError('Unsafe video device hook path')
    hook.write_bytes(VIDEO_DEVICE_HOOK.read_bytes())
    hook.chmod(0o755)


def configure_beeper_device(target):
    config = target / 'etc/mdev.conf'
    if config.is_symlink() or not config.is_file():
        raise ValueError('Missing packaged mdev configuration')
    source = config.read_text()
    marker = 'SUBSYSTEM=input;.*  root:input 0660\n'
    if source.count(marker) != 1:
        raise ValueError('Unexpected packaged mdev input rule')
    config.write_text(source.replace(marker,
        'SUBSYSTEM=input;(input/)?event[0-9]+\troot:input 0660 @/usr/libexec/k2-unlocked/beeper-device\n'
        + marker))
    hook = target / 'usr/libexec/k2-unlocked/beeper-device'
    hook.parent.mkdir(parents=True, exist_ok=True)
    if hook.is_symlink():
        raise ValueError('Unsafe beeper device hook path')
    hook.write_bytes(BEEPER_DEVICE_HOOK.read_bytes())
    hook.chmod(0o755)


def configure_wifi_readiness(target):
    hook = target / 'etc/network/if-pre-up.d/k2-wifi-ready'
    hook.parent.mkdir(parents=True, exist_ok=True)
    if hook.is_symlink():
        raise ValueError('Unsafe Wi-Fi readiness hook path')
    hook.write_bytes(WIFI_READY_HOOK.read_bytes())
    hook.chmod(0o755)


def configure_serial_devices(target):
    config = target / 'etc/mdev.conf'
    if config.is_symlink() or not config.is_file():
        raise ValueError('Missing packaged mdev configuration')
    source = config.read_text()
    marker = 'ttyACM[0-9]+\troot:dialout 0660 @ln -sf $MDEV modem\n'
    if source.count(marker) != 1:
        raise ValueError('Unexpected packaged mdev serial rule')
    config.write_text(source.replace(marker,
        '-ttyACM[0-9]+\troot:dialout 0660 */usr/libexec/k2-unlocked/serial-device\n' + marker))
    hook = target / 'usr/libexec/k2-unlocked/serial-device'
    hook.parent.mkdir(parents=True, exist_ok=True)
    if hook.is_symlink():
        raise ValueError('Unsafe serial device hook path')
    hook.write_bytes(SERIAL_DEVICE_HOOK.read_bytes())
    hook.chmod(0o755)


def configure_network_readiness(target):
    service = target / 'etc/init.d/networking'
    if service.is_symlink() or not service.is_file():
        raise ValueError('Missing packaged networking service')
    if re.search(r'(?m)^\s*start_pre\s*\(', service.read_text()):
        raise ValueError('Packaged networking already defines a startup hook')
    hook = target / 'usr/libexec/k2-unlocked/network-ready'
    hook.parent.mkdir(parents=True, exist_ok=True)
    if hook.is_symlink():
        raise ValueError('Unsafe network readiness hook path')
    hook.write_bytes(NETWORK_READY_HOOK.read_bytes())
    hook.chmod(0o755)


def enable_services(target, levels):
    for level, services in levels.items():
        folder = target / 'etc/runlevels' / level
        folder.mkdir(parents=True, exist_ok=True)
        for service in services:
            if not (target / 'etc/init.d' / service).is_file():
                raise ValueError('Required packaged OpenRC service missing: ' + service)
            (folder / service).symlink_to('/etc/init.d/' + service)


def configure_sysctl(target):
    settings = {
        'net.ipv4.tcp_syncookies': 1,
        'net.ipv4.conf.default.rp_filter': 1,
        'net.ipv4.conf.all.rp_filter': 1,
        'net.ipv4.ping_group_range': '999 59999',
        'net.ipv4.conf.all.accept_redirects': 0,
        'net.ipv4.conf.all.secure_redirects': 1,
        'net.ipv4.conf.all.accept_source_route': 0,
        'net.ipv4.tcp_rfc1337': 1,
        'net.ipv6.conf.all.accept_redirects': 0,
        'net.ipv6.conf.all.accept_source_route': 0,
        'net.ipv6.conf.default.use_tempaddr': 2,
        'net.ipv6.conf.all.use_tempaddr': 2,
        'kernel.panic': 120,
        'fs.protected_hardlinks': 1,
        'fs.protected_symlinks': 1,
    }
    folder = target / 'etc/sysctl.d'
    folder.mkdir(parents=True, exist_ok=True)
    profile = folder / '00-alpine.conf'
    profile.write_text(
        '# K2 Unlocked policy; overrides the same-named Alpine vendor profile.\n'
        '# The BPF syscall is not enabled in this kernel.\n'
        + ''.join(f'{key} = {value}\n' for key, value in settings.items()))
    profile.chmod(0o644)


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


def configure_ethernet_dhcp(target):
    executor = target / 'usr/libexec/ifupdown-ng/dhcp'
    if executor.is_symlink() or not executor.is_file():
        raise ValueError('Missing packaged ifupdown-ng DHCP executor')
    source = executor.read_text()
    launch = '\t\t${MOCK} /sbin/udhcpc -b -R -p /var/run/udhcpc.$IFACE.pid -i $IFACE $optargs\n'
    if source.count(launch) != 1:
        raise ValueError('Unexpected packaged ifupdown-ng DHCP client launch')
    worker = target / 'usr/libexec/k2-unlocked/ethernet-dhcp'
    worker.parent.mkdir(parents=True, exist_ok=True)
    if worker.is_symlink():
        raise ValueError('Unsafe Ethernet DHCP worker path')
    worker.write_bytes(ETHERNET_DHCP.read_bytes())
    worker.chmod(0o755)
    deferred = (
        '\t\tif [ -z "$MOCK" ] && [ "$IFACE" = eth0 ] &&\n'
        '\t\t   [ "$(cat /sys/class/net/eth0/carrier 2>/dev/null)" = 0 ]; then\n'
        '\t\t\tstart-stop-daemon --start --background --make-pidfile \\\n'
        '\t\t\t    --pidfile /var/run/udhcpc.eth0.pid \\\n'
        '\t\t\t    --exec /usr/libexec/k2-unlocked/ethernet-dhcp -- $optargs\n'
        '\t\t\treturn $?\n'
        '\t\tfi\n'
    )
    executor.write_text(source.replace(launch, deferred + launch))


def configure_logging(target):
    config = target / 'etc/nginx/nginx.conf'
    if config.is_symlink() or not config.is_file():
        raise ValueError('Missing packaged nginx configuration')
    source = config.read_bytes()
    directives = {
        # nginx otherwise adds its compiled-in error file alongside syslog.
        b'error_log /var/log/nginx/error.log warn;':
            b'error_log stderr crit;\n'
            b'error_log syslog:server=unix:/dev/log,facility=daemon,tag=k2_nginx warn;',
        b'access_log /var/log/nginx/access.log main;':
            b'access_log syslog:server=unix:/dev/log,facility=local6,tag=k2_nginx_access,severity=info main;',
    }
    if any(source.count(line) != 1 for line in directives):
        raise ValueError('Unexpected packaged nginx log configuration')
    for original, replacement in directives.items():
        source = source.replace(original, replacement)
    config.write_bytes(source)
    # Keep high-volume HTTP access records out of the operational log.
    (target / 'etc/syslog.conf').write_text(
        '*.*;local6.none /var/log/messages\n'
        'local6.* /var/log/nginx-access.log\n')
    (target / 'etc/conf.d/syslog').write_text('SYSLOGD_OPTS="-t -s 128 -b 2"\n')


def configure_timezone(target):
    zone = target / 'usr/share/zoneinfo/Etc/UTC'
    if not zone.is_file() or zone.read_bytes()[:4] != b'TZif':
        raise ValueError('Packaged UTC time-zone data is missing or invalid')
    # Image assembly seeds UTC; runtime timezone.set replaces these in OverlayFS.
    (target / 'etc/timezone').write_text('Etc/UTC\n')
    (target / 'etc/timezone').chmod(0o644)
    localtime = target / 'etc/localtime'
    if localtime.exists() or localtime.is_symlink():
        localtime.unlink()
    localtime.symlink_to('/usr/share/zoneinfo/Etc/UTC')


def verify_timezone(target):
    if ((target / 'etc/timezone').read_text().strip() != 'Etc/UTC' or
            (target / 'etc/localtime').readlink().as_posix() != '/usr/share/zoneinfo/Etc/UTC' or
            (target / 'usr/share/zoneinfo/Etc/UTC').read_bytes()[:4] != b'TZif'):
        raise ValueError('Initial UTC time-zone configuration is inconsistent')


def configure_linux(target):
    configure_video_devices(target)
    configure_beeper_device(target)
    configure_serial_devices(target)
    configure_wifi_executor(target)
    configure_ethernet_dhcp(target)
    configure_wifi_readiness(target)
    configure_network_readiness(target)
    configure_sysctl(target)
    configure_logging(target)
    configure_timezone(target)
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
    (target / 'mnt/exUDISK').mkdir(mode=0o755, parents=True, exist_ok=True)
    (target / 'etc/k2-unlocked').mkdir(exist_ok=True)
