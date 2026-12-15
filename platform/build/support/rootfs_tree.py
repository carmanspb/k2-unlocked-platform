# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Inspect, configure and export the shared Alpine rootfs tree."""
import os
import re
import tarfile

from runtime_contents import runtime_content_reason

RUNTIME_PREFIX = 'usr/lib/k2-unlocked'
SFTP_SERVER = 'usr/lib/ssh/sftp-server'
# Stable IDs for image updates and distribution permission setup.
CONFIG_GROUP = 'k2-config'
CONFIG_GID = 415
APPLICATION_IDS = {'klipper': 410, 'moonraker': 411, 'touchscreen': 412,
                   'camera': 413, 'creality-bridge': 414}
DEVICE_GROUP_MEMBERS = {
    'dialout': ('klipper',),
    'video': ('camera', 'touchscreen'),
    'input': ('touchscreen',),
}


def extract_base(archive, target, *, preserve_modes=False):
    def filter_member(info, destination):
        filtered = tarfile.tar_filter(info, destination)
        if preserve_modes and filtered.mode is not None:
            # Preserve writable directories and sticky bits from our own export.
            filtered = filtered.replace(mode=info.mode & 0o1777)
        return filtered

    with tarfile.open(archive) as source:
        for member in source:
            if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
                raise ValueError('Unexpected special file in base archive')
        # Alpine legitimately uses absolute target symlinks. tar_filter permits
        # those while rejecting member paths that escape through earlier links.
        source.extractall(target, filter=filter_member)


def application_account_entries():
    return {
        'passwd': [f'{name}:x:{number}:{number}:{name}:/dev/null:/sbin/nologin'
                   for name, number in APPLICATION_IDS.items()],
        'group': [f'{name}:x:{number}:' + ('moonraker' if name == 'klipper' else '')
                  for name, number in APPLICATION_IDS.items()] +
                 [f'{CONFIG_GROUP}:x:{CONFIG_GID}:' + ','.join(APPLICATION_IDS)],
        'shadow': [f'{name}:!:0:0:99999:7:::' for name in APPLICATION_IDS],
    }


def add_application_accounts(target):
    databases = {}
    reserved_ids = {str(number) for number in (*APPLICATION_IDS.values(), CONFIG_GID)}
    lengths = {'passwd': 7, 'group': 4, 'shadow': 9}
    for database, additions in application_account_entries().items():
        path = target / 'etc' / database
        lines = path.read_text().splitlines()
        for line in lines:
            fields = line.split(':')
            if len(fields) != lengths[database]:
                raise ValueError('Invalid account database: /etc/' + database)
            if (fields[0] in APPLICATION_IDS or (database == 'group' and fields[0] == CONFIG_GROUP) or
                    (database in ('passwd', 'group') and fields[2] in reserved_ids)):
                raise ValueError('Packaged account conflicts with reserved application identity: ' + fields[0])
            if database == 'group' and set(fields[3].split(',')) & APPLICATION_IDS.keys():
                raise ValueError('Packaged group already grants access to an application account: ' + fields[0])
        if database == 'group':
            lines = add_device_group_members(lines)
        databases[path] = lines + additions
    for path, lines in databases.items():
        path.write_text('\n'.join(lines) + '\n')


def add_device_group_members(lines):
    pending = dict(DEVICE_GROUP_MEMBERS)
    result = []
    for line in lines:
        group, password, gid, members = line.split(':')
        wanted = pending.pop(group, ())
        members = ','.join(dict.fromkeys(filter(None, (*members.split(','), *wanted))))
        result.append(':'.join((group, password, gid, members)))
    if pending:
        raise ValueError('Packaged device group missing: ' + ', '.join(sorted(pending)))
    return result


def installed_packages(target):
    result = {}
    for entry in (target / 'lib/apk/db/installed').read_text().split('\n\n'):
        fields = dict(line.split(':', 1) for line in entry.splitlines() if ':' in line)
        if 'P' in fields:
            if fields['P'] in result:
                raise ValueError('Duplicate installed package')
            result[fields['P']] = fields['V']
    return result


def validate_accounts(target):
    rows = [line.split(':') for line in (target / 'etc/shadow').read_text().splitlines()]
    if any(len(row) != 9 or row[1] != '!' for row in rows):
        raise ValueError('Generic system contains an unlocked account')
    users = [line.split(':') for line in (target / 'etc/passwd').read_text().splitlines()]
    if (any(len(user) != 7 for user in users) or
            [user[0] for user in users if user[2] == '0'] != ['root'] or
            any(user[0] != 'root' and user[6] != '/sbin/nologin' for user in users)):
        raise ValueError('Only root may have an interactive account')
    if not any(user[0] == 'klogd' and user[2] != '0' and user[6] == '/sbin/nologin' for user in users):
        raise ValueError('Packaged kernel logger lacks its non-login service account')
    for database, expected_entries in application_account_entries().items():
        lines = (target / 'etc' / database).read_text().splitlines()
        installed = [line for line in lines if line.partition(':')[0] in (APPLICATION_IDS.keys() | {CONFIG_GROUP})]
        if sorted(installed) != sorted(expected_entries):
            raise ValueError('Application service account contract differs in /etc/' + database)
        if database == 'group':
            for line in lines:
                name, _, _, members = line.split(':')
                if name in APPLICATION_IDS or name == CONFIG_GROUP:
                    continue
                installed = set(members.split(',')) & APPLICATION_IDS.keys()
                if installed != set(DEVICE_GROUP_MEMBERS.get(name, ())):
                    raise ValueError('Unexpected service membership in group ' + name)
            if any(not any(line.startswith(name + ':') for line in lines)
                   for name in DEVICE_GROUP_MEMBERS):
                raise ValueError('Packaged device group missing')


def validate_target(target, expected):
    if installed_packages(target) != expected:
        raise ValueError('Installed package inventory differs from pinned inputs')
    required = ('sbin/apk', 'sbin/openrc', 'sbin/openrc-run', 'usr/sbin/dropbear', 'usr/bin/python3',
                'usr/bin/fw_printenv', 'usr/bin/fw_setenv', 'usr/sbin/kexec',
                'usr/sbin/chronyd', 'sbin/ifup', 'sbin/wpa_supplicant',
                'sbin/modprobe', 'bin/findmnt', 'usr/bin/nano', 'usr/bin/curl', 'usr/bin/zip',
                'usr/bin/unzip', 'usr/bin/less', 'usr/bin/wget', 'usr/sbin/nginx',
                'usr/bin/ffmpeg', 'usr/sbin/iwgetid', 'usr/bin/taskset', 'usr/bin/openssl',
                'etc/ssl/certs/ca-certificates.crt', SFTP_SERVER)
    for name in required:
        path = target / name
        if not (path.is_file() or path.is_symlink()):
            raise ValueError('Required packaged runtime file missing: ' + name)
    if os.path.lexists(target / 'etc/nginx/http.d/default.conf'):
        raise ValueError('Packaged nginx default server is present')
    if any(os.path.lexists(level / 'nginx') for level in (target / 'etc/runlevels').glob('*')):
        raise ValueError('Generic system has an enabled web server')
    if (target / 'usr/libexec/k2-unlocked/storage-activate').exists():
        raise ValueError('Distribution storage activation is not a generic platform input')
    forbidden = ('k2-diagnostic', 'k2-slotlog', 'kernel-test', 'k2-minimal')
    for path in target.rglob('*'):
        name = path.name
        relative = path.relative_to(target).as_posix()
        if (name.startswith(forbidden) or name in ('authorized_keys', 'ssh_password_hash',
                'root-password.sha512') or relative == 'etc/wpa_supplicant/wpa_supplicant.conf' or
                (name.startswith('dropbear_') and name.endswith('_host_key'))):
            raise ValueError('Private provisioning or diagnostic payload in generic system')
    validate_accounts(target)


def package_ownership(target):
    """Recover target IDs from apk's database; PRoot does not persist chown."""
    owners = {}
    for record in (target / 'lib/apk/db/installed').read_text().split('\n\n'):
        folder = filename = None
        for line in record.splitlines():
            if line.startswith('F:'):
                folder, filename = line[2:], None
            elif line.startswith('R:'):
                if folder is None:
                    raise ValueError('Package file lacks a directory')
                filename = folder + '/' + line[2:]
            elif line.startswith(('M:', 'a:')):
                name = folder if line[0] == 'M' else filename
                fields = line[2:].split(':')
                if (not name or name.startswith('/') or
                        any(part in ('', '.', '..') for part in name.split('/')) or
                        len(fields) != 3 or not all(re.fullmatch('[0-9]+', value) for value in fields[:2])):
                    raise ValueError('Invalid packaged ownership record')
                owner = tuple(map(int, fields[:2]))
                if name in owners and owners[name] != owner:
                    raise ValueError('Conflicting packaged ownership')
                owners[name] = owner
    return owners


def development_headers(target):
    paths = (target / 'usr/include', target / 'usr/lib')
    return sorted(path.relative_to(target).as_posix() for directory in paths
                  for path in directory.rglob('*')
                  if path.is_file() and path.suffix in {'.h', '.hpp', '.pxd'})


def venv_build_files(target):
    prefix = target / RUNTIME_PREFIX / 'venvs'
    suffixes = {'.a', '.asm', '.c', '.cpp', '.obj', '.pyc'}
    return sorted(path.relative_to(target).as_posix() for path in prefix.rglob('*')
                  if path.is_file() and (path.suffix in suffixes or path.name == 'cffi-gen-src'))


def export_tar(target, destination, omit=()):
    # Preserve packaged target IDs, never the build host's ownership. PRoot's
    # fake-root view cannot be used to stat target IDs from the host filesystem.
    owners = package_ownership(target)
    omitted = set(omit)

    def normalized(info):
        info.uid, info.gid = owners.get(info.name, (0, 0))
        if info.name == RUNTIME_PREFIX or info.name.startswith(RUNTIME_PREFIX + '/'):
            if info.isdir():
                info.mode = 0o755
            elif info.isfile() or info.islnk():
                info.mode = 0o755 if info.mode & 0o111 else 0o644
        info.uname = info.gname = ''
        info.mtime = 0
        info.pax_headers = {}
        return info
    with tarfile.open(destination, 'w', format=tarfile.PAX_FORMAT) as archive:
        for path in sorted(target.rglob('*')):
            name = path.relative_to(target).as_posix()
            if name in omitted or runtime_content_reason(name):
                continue
            archive.add(path, arcname=name,
                        recursive=False, filter=normalized)


