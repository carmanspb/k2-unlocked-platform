"""Archive active printer and service settings before replacing a K2 slot."""
from contextlib import contextmanager, ExitStack
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import stat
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
        config = root
        for part in ('.k2-unlocked', 'printer_data', 'config'):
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
        yield config, backups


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
    with locations(udisk, create=True) as (config, backups):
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


def reset(udisk, saved):
    # The RAM installer is the only writer. Recheck the complete tree after slot readback.
    name, checksum, snapshot = saved
    with locations(udisk) as (config, backups):
        info = os.stat(name, dir_fd=backups, follow_symlinks=False)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid()
                and info.st_gid == CONFIG_GID and stat.S_IMODE(info.st_mode) == 0o640,
                'Unsafe firmware configuration backup')
        with regular(backups, name, info) as archive:
            require(digest(archive) == checksum, 'Firmware configuration backup changed')
        current = {path: identity(info) for _, _, path, info in entries(config)}
        require(current == {path: record[0] for path, record in snapshot.items()},
                'Printer configuration changed')
        for parent, leaf, path, info in entries(config):
            if stat.S_ISREG(info.st_mode):
                require(snapshot[path][0] == identity(info), 'Printer configuration changed during reset')
                os.unlink(leaf, dir_fd=parent)
                os.fsync(parent)
