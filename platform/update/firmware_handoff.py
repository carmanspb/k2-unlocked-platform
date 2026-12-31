"""Executed from private RAM only after K2 System verifies the installer."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import stat
import struct
import subprocess
import time
import zipfile

import firmware_validation as validation


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def kernel_image(boot):
    require(len(boot) == 16 << 20 and boot[:8] == b'ANDROID!', 'Invalid boot image')
    size = struct.unpack_from('<I', boot, 8)[0]
    require(struct.unpack_from('<II', boot, 36) == (2048, 2), 'Expected Android boot v2')
    image = boot[2048:2048 + size]
    magic, start, end = struct.unpack_from('<III', image, 36)
    require(magic == 0x016f2818 and start == 0 and 48 < end <= size == len(image), 'Invalid ARM zImage')
    return image[:end]


def verify_reservations(tree):
    offset = struct.unpack_from('>I', tree, 16)[0]
    require(offset >= 40 and offset % 8 == 0, 'Invalid reservation offset')
    ranges = []
    while offset + 16 <= len(tree):
        base, size = struct.unpack_from('>QQ', tree, offset)
        offset += 16
        if not size:
            break
        require(base + size <= 1 << 64, 'Invalid memory range')
        ranges.append((base, base + size))
    else:
        raise ValueError('Missing reservation terminator')
    covered = 0x41900000
    for start, end in sorted(ranges):
        if start <= covered:
            covered = max(covered, end)
    require(covered >= 0x42000000, 'Unprotected secure firmware RAM')


def start_upgrade_log(mount, event='Starting firmware upgrade'):
    # Replace the previous entry atomically, without opening an existing link.
    try:
        temp = mount / ('.k2-upgrade-' + os.urandom(8).hex())
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, 'w', encoding='ascii') as stream:
                print(time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime()),
                      event, file=stream, flush=True)
                os.fsync(stream.fileno())
            temp.replace(mount / 'K2-upgrade.log')
            directory = os.open(mount, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            temp.unlink(missing_ok=True)
    except OSError:
        pass  # A log failure must not block recovery.


def append_upgrade_log(event, mount=Path('/mnt/UDISK')):
    # Use the existing log, not the assessment bound to the candidate cmdline.
    try:
        flags = os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(mount / 'K2-upgrade.log', flags), 'a', encoding='ascii') as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
                return
            print(time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime()),
                  event, file=stream, flush=True)
            os.fsync(stream.fileno())
    except OSError:
        pass  # An unavailable log must not block recovery.


def check_settings_paths(mount):
    # The signed launcher runs alone. Leave archive and file checks to the RAM updater.
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    with ExitStack() as stack:
        def directory(name, parent=None):
            fd = os.open(name, flags, dir_fd=parent)
            stack.callback(os.close, fd)
            return fd

        base = directory('.k2-unlocked', directory(mount))
        directory('config', directory('printer_data', base))
        platform = directory('platform', directory('system', base))
        require('update-handoff.json' not in os.listdir(platform), 'Cannot reset during an updater handoff')


def prepare_settings(mount):
    try:
        check_settings_paths(mount)
    except (OSError, ValueError):
        start_upgrade_log(mount, 'Stopped before restart: settings paths or update handoff unavailable')
        raise
    start_upgrade_log(mount)


def load(directory, archive, digest):
    fd = os.open(archive, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(fd)
        # Mirror pair_transaction.source_open before entering the RAM installer.
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1
                and stat.S_IMODE(info.st_mode) == 0o600, 'Unsafe firmware ZIP')
        require(hashlib.file_digest(stream, 'sha256').hexdigest() == digest, 'Firmware ZIP changed')
        with zipfile.ZipFile(stream) as package:
            require(package.getinfo('boot.img').file_size == 16 << 20, 'Wrong boot size')
            boot = package.read('boot.img')
            (directory / 'zImage').write_bytes(kernel_image(boot))
    prepare_settings(archive.parent.parent)
    args = Path('/proc/cmdline').read_text().split()
    roots = [arg for arg in args if arg.startswith('root=')]
    require(roots in (['root=/dev/mmcblk0p6'], ['root=/dev/mmcblk0p7']), 'Ambiguous source slot')
    require(not any(arg.startswith(('k2_maintenance=', 'k2_update_trial=', 'k2_hw=', 'k2_archive=')) for arg in args), 'Pending update')
    outer = Path('/.k2-slot')
    device = Path(roots[0].split('=', 1)[1])
    require(outer.is_mount() and outer.stat().st_dev == device.stat().st_rdev,
            'Active overlay mount disagrees with boot arguments')
    require(Path('/sys/kernel/kexec_loaded').read_text().strip() == '0', 'Another kernel is loaded')
    args = [a for a in args if not a.startswith(('init=', 'rdinit=', 'k2_dev_origin='))]
    args += ['rdinit=/init', 'k2_maintenance=1', 'k2_archive=' + digest]
    tree = Path('/sys/firmware/fdt').read_bytes()
    require(tree[:4] == b'\xd0\x0d\xfe\xed' and len(tree) == struct.unpack_from('>I', tree, 4)[0],
            'Invalid live device tree')
    verify_reservations(tree)
    tree, token = validation.prepare(archive.parent.parent, boot, tree, args)
    verify_reservations(tree)
    args.append('k2_hw=' + token)
    (directory / 'board.dtb').write_bytes(tree)
    append_upgrade_log('Candidate kernel load requested', archive.parent.parent)
    subprocess.run(['kexec', '--load', '--type=zImage', '--dtb=' + str(directory / 'board.dtb'),
                    '--initrd=' + str(directory / 'installer.cpio.gz'), '--command-line=' + ' '.join(args),
                    str(directory / 'zImage')], check=True)
    require(Path('/sys/kernel/kexec_loaded').read_text().strip() == '1', 'Candidate kernel not loaded')
    append_upgrade_log('Candidate kernel load passed', archive.parent.parent)


def execute():
    frozen = '/.k2-slot'
    readonly = []
    append_upgrade_log('Attempting candidate kernel execution (startup not yet verified)')
    try:
        os.sync()
        for mount in ('/mnt/UDISK', '/', '/.k2-slot/writable'):
            subprocess.run(['/bin/busybox', 'mount', '-o', 'remount,ro', mount], check=True)
            readonly.append(mount)
        if os.fork() == 0:
            time.sleep(15)
            os.execl('/sbin/fsfreeze', 'fsfreeze', '-u', frozen)
        subprocess.run(['/sbin/fsfreeze', '-f', frozen], check=True)
        subprocess.run(['kexec', '--exec', '--no-ifdown'], check=True)
        raise RuntimeError('kexec returned')
    finally:
        subprocess.run(['/sbin/fsfreeze', '-u', frozen])
        for mount in reversed(readonly):
            subprocess.run(['/bin/busybox', 'mount', '-o', 'remount,rw', mount])
        append_upgrade_log('Candidate kernel execution returned; handoff failed')


if __name__ == '__main__':
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == '--verify-package':
        with zipfile.ZipFile(sys.argv[2]) as package:
            boot = package.read('boot.img')
            kernel_image(boot)
            for candidate in validation.candidate_trees(boot).values():
                verify_reservations(candidate)
    elif sys.argv[1:] == ['execute']:
        execute()
    else:
        archive = Path(sys.argv[1])
        try:
            load(Path(sys.argv[0]).parent, archive, sys.argv[2])
        except Exception:
            append_upgrade_log('Candidate kernel load failed', archive.parent.parent)
            raise
