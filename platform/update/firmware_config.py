"""Archive active printer and service settings before replacing a K2 slot."""
from contextlib import contextmanager, ExitStack
import gzip
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import time

from pair_storage import require

# Stable IDs from platform/build/support/rootfs_tree.py. The RAM root has no NSS database.
MOONRAKER_UID = 411
CONFIG_GID = 415
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def mount_id(fd):
    # Also reject same-device bind mounts.
    fields = Path(f'/proc/self/fdinfo/{fd}').read_text().splitlines()
    value, = [line.split()[1] for line in fields if line.startswith('mnt_id:')]
    return value


@contextmanager
def directory(parent, name):
    fd = os.open(name, DIRECTORY, dir_fd=parent)
    try:
        require(mount_id(fd) == mount_id(parent), 'Unexpected mount in printer configuration')
        yield fd
    finally:
        os.close(fd)


@contextmanager
def locations(udisk, create=False):
    with ExitStack() as stack:
        root = os.open(udisk, DIRECTORY)
        stack.callback(os.close, root)
        base = stack.enter_context(directory(root, '.k2-unlocked'))
        config = base
        for part in ('printer_data', 'config'):
            config = stack.enter_context(directory(config, part))
        info = os.fstat(config)
        require((info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (MOONRAKER_UID, CONFIG_GID, 0o2770),
                'Unexpected printer configuration permissions')
        created = False
        if create:
            try:
                os.mkdir('backups', 0o700, dir_fd=config)
                created = True
            except FileExistsError:
                pass
        backups = stack.enter_context(directory(config, 'backups'))
        if created:
            os.fchmod(backups, 0o750)
            os.fsync(backups)
            os.fsync(config)
        info = os.fstat(backups)
        require((info.st_uid, info.st_gid) == (os.geteuid(), CONFIG_GID)
                and stat.S_IMODE(info.st_mode) in (0o750, 0o3770),
                'Unexpected configuration backup permissions')
        yield config, backups, base


def identity(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_ctime_ns, info.st_mtime_ns


def entries(parent, prefix='config'):
    for name in sorted(os.listdir(parent)):
        if prefix == 'config' and name == 'backups':
            continue
        require('\\' not in name and name not in ('.', '..'), 'Invalid config name')
        path = prefix + '/' + name
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if stat.S_ISDIR(info.st_mode):
            with directory(parent, name) as child:
                require(identity(os.fstat(child)) == identity(info), 'Config directory changed')
                yield parent, name, path, info
                yield from entries(child, path)
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Unsafe printer config file')
            if name.lower().endswith('.tk') or name.lower() in ('moonraker.secrets', '.moonraker.secrets'):
                continue
            yield parent, name, path, info


@contextmanager
def regular(parent, name, expected):
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
    with os.fdopen(fd, 'rb') as source:
        require(mount_id(fd) == mount_id(parent) and identity(os.fstat(fd)) == identity(expected),
                'Configuration file changed or mounted')
        yield source
        require(identity(os.fstat(fd)) == identity(expected), 'Configuration file changed during backup')


def digest(stream):
    return hashlib.file_digest(stream, 'sha256').digest()


def write_archive(config, output):
    snapshot = {}
    with tarfile.open(fileobj=output, mode='w:gz') as archive:
        for parent, name, path, info in entries(config):
            header = tarfile.TarInfo(path)
            header.uid, header.gid = info.st_uid, info.st_gid
            header.mode, header.mtime = stat.S_IMODE(info.st_mode), int(info.st_mtime)
            if stat.S_ISDIR(info.st_mode):
                header.type = tarfile.DIRTYPE
                archive.addfile(header)
                checksum = None
            else:
                header.size = info.st_size
                with regular(parent, name, info) as source:
                    archive.addfile(header, source)
                    source.seek(0)
                    checksum = digest(source)
            snapshot[path] = identity(info), checksum
    return snapshot


def verify(stream, snapshot):
    stream.seek(0)
    remaining = dict(snapshot)
    with gzip.GzipFile(fileobj=stream, mode='rb') as compressed:
        with tarfile.open(fileobj=compressed, mode='r:') as archive:
            for member in archive:
                require(member.name in remaining, 'Unexpected configuration backup entry')
                _, checksum = remaining.pop(member.name)
                if checksum is None:
                    require(member.isdir(), 'Wrong configuration directory type')
                else:
                    require(member.isfile() and digest(archive.extractfile(member)) == checksum,
                            'Configuration backup checksum mismatch')
        require(not remaining, 'Incomplete configuration backup')
        while compressed.read(65536):  # Consume padding and verify the gzip trailer.
            pass


def backup(udisk):
    suffix = time.strftime('%Y%m%d-%H%M%S', time.gmtime()) + '-' + os.urandom(12).hex()
    temp = '.k2-backup-' + suffix
    name = 'config-firmware-' + suffix + '.tar.gz'
    with locations(udisk, create=True) as (config, backups, base):
        check_reinstall(base)
        fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600, dir_fd=backups)
        try:
            with os.fdopen(fd, 'w+b') as output:
                snapshot = write_archive(config, output)
                output.flush()
                os.fsync(fd)
                require(shutil.disk_usage(backups).free > (32 << 20), 'Insufficient UDISK space after config backup')
                verify(output, snapshot)
                output.seek(0)
                checksum = digest(output)
                os.fchown(fd, -1, CONFIG_GID)
                os.fchmod(fd, 0o640)
                os.fsync(fd)
                os.link(temp, name, src_dir_fd=backups, dst_dir_fd=backups, follow_symlinks=False)
        finally:
            os.unlink(temp, dir_fd=backups)
        os.fsync(backups)
        return name, checksum, snapshot


def check_reinstall(base, *, commit=False):
    # Current images recreate missing settings from the installed defaults.
    # Only legacy images need an existing version record moved before reset.
    with directory(base, 'system') as system, directory(system, 'platform') as platform:
        names = os.listdir(platform)
        require('update-handoff.json' not in names, 'Cannot reset during an updater handoff')
        applied = 'applied-firmware-version'
        pending = 'reset-firmware-version'
        if applied not in names and pending not in names:
            return
        require(applied not in names or pending not in names, 'Conflicting legacy reset records')
        marker = applied if applied in names else pending
        info = os.stat(marker, dir_fd=platform, follow_symlinks=False)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid()
                and stat.S_IMODE(info.st_mode) == 0o600, 'Unsafe provisioning marker')
        with regular(platform, marker, info) as source:
            require(re.fullmatch(rb'[A-Za-z0-9][A-Za-z0-9.+_-]{0,127}\n', source.read(130)),
                    'Invalid firmware version')
        if commit and marker == applied:
            os.replace(applied, pending, src_dir_fd=platform, dst_dir_fd=platform)
            os.fsync(platform)


def verify_snapshot(config, backups, saved):
    name, checksum, snapshot = saved
    info = os.stat(name, dir_fd=backups, follow_symlinks=False)
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid()
            and info.st_gid == CONFIG_GID and stat.S_IMODE(info.st_mode) == 0o640,
            'Unsafe firmware configuration backup')
    with regular(backups, name, info) as archive:
        require(digest(archive) == checksum, 'Firmware configuration backup changed')
    current = {path: identity(info) for _, _, path, info in entries(config)}
    require(current == {path: record[0] for path, record in snapshot.items()},
            'Printer configuration changed')


def preflight(udisk, saved):
    # Reopen the published archive before changing the boot default or writing a slot.
    with locations(udisk) as (config, backups, base):
        verify_snapshot(config, backups, saved)
        check_reinstall(base)


def saved_config(udisk, saved, name):
    record = saved[2].get('config/' + name)
    if record is None:
        return None
    with locations(udisk) as (config, _, _base):
        info = os.stat(name, dir_fd=config, follow_symlinks=False)
        require(identity(info) == record[0] and info.st_size <= 8 << 20, 'Invalid printer settings')
        with regular(config, name, info) as source:
            data = source.read()
            require(hashlib.sha256(data).digest() == record[1], 'Printer settings changed')
            return data


INCLUDE = re.compile(rb'([ \t]*)(#[ \t]*)?(\[include[ \t]+([\w.-]+\.cfg)\][ \t]*(?:[#;][^\r\n]*)?\r?\n?)')


def hardware_settings(previous, template):
    # Only the target template supplies executable configuration.
    choices = {}
    for line in previous.splitlines():
        match = INCLUDE.fullmatch(line)
        if match:
            choices.setdefault(match[4], []).append(match[2] is None)
    output = []
    for line in template.splitlines(keepends=True):
        match = INCLUDE.fullmatch(line)
        if match and match[4] in choices:
            selected = choices[match[4]]
            require(len(selected) == 1, 'Ambiguous hardware selection')
            line = match[1] + (b'' if selected[0] else b'# ') + match[3]
        output.append(line)
    return b''.join(output)


def merge_overrides(udisk, saved, installer=Path('/installer')):
    previous = saved_config(udisk, saved, 'printer-overrides.cfg')
    if previous is None:
        return None
    template = (installer / 'printer-overrides.cfg').read_bytes()
    return hardware_settings(previous, template)


def merge_printer(udisk, saved, model, installer=Path('/installer')):
    # Use the target firmware's settings service before changing the boot slot.
    profile = {'k2-plus': 'K2Plus.cfg', 'k2-pro': 'K2Pro.cfg'}[model]
    data = saved_config(udisk, saved, 'printer.cfg')
    if data is None:
        return None
    result = subprocess.run([installer / 'settings', '-merge-printer', installer / profile],
                            input=data, stdout=subprocess.PIPE, timeout=30, check=False)
    require(result.returncode == 0 and len(result.stdout) <= 8 << 20, 'Cannot merge printer calibration')
    require(b'#*#' not in data or b'#*#' in result.stdout, 'Missing saved calibration')
    return result.stdout or None


def install_config(config, name, content):
    temp = '.printer-' + os.urandom(12).hex()
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=config)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fchown(fd, MOONRAKER_UID, CONFIG_GID)
            os.fchmod(fd, 0o660)
            os.fsync(fd)
        os.replace(temp, name, src_dir_fd=config, dst_dir_fd=config)
    except BaseException:
        os.unlink(temp, dir_fd=config)
        raise


def reset(udisk, saved, printer=None, overrides=None):
    # Check again after both partition readbacks, before removing any settings.
    with locations(udisk) as (config, backups, base):
        verify_snapshot(config, backups, saved)
        check_reinstall(base, commit=True)
        snapshot = saved[2]
        for parent, leaf, path, info in entries(config):
            if stat.S_ISREG(info.st_mode):
                require(snapshot[path][0] == identity(info), 'Printer configuration changed during reset')
                if path == 'config/k2-unlocked-services/touchscreen-preferences.cfg':
                    # Older backends store setup completion here until first migration.
                    continue
                if path == 'config/printer.cfg' and printer:
                    install_config(parent, leaf, printer)
                elif path == 'config/printer-overrides.cfg' and overrides:
                    install_config(parent, leaf, overrides)
                else:
                    os.unlink(leaf, dir_fd=parent)
                os.fsync(parent)
