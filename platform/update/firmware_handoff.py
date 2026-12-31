"""Executed from private RAM only after K2 System verifies the installer."""
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import re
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


def reserved_ranges(tree):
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
    return ranges


def verify_reservations(tree):
    ranges = reserved_ranges(tree)
    covered = 0x41900000
    for start, end in sorted(ranges):
        if start <= covered:
            covered = max(covered, end)
    require(covered >= 0x42000000, 'Unprotected secure firmware RAM')


def parse_segments(lines):
    segments = {}
    counts = set()
    for line in lines:
        if line.startswith(b'segment['):
            match = re.fullmatch(rb'segment\[(\d+)\]\.(buf|bufsz|mem|memsz)'
                                 rb'\s*=\s*(0x[0-9a-fA-F]+)\s*', line)
            require(match is not None, 'Malformed kernel segment report')
            index, name, value = match.groups()
            if name == b'buf':  # Userspace pointer, not a physical allocation.
                continue
            fields = segments.setdefault(int(index), {})
            value = int(value, 16)
            require(name not in fields or fields[name] == value, 'Conflicting kernel segment report')
            fields[name] = value
        elif line.startswith(b'nr_segments'):
            match = re.fullmatch(rb'nr_segments\s*=\s*(\d+)\s*', line)
            require(match is not None, 'Malformed kernel segment count')
            counts.add(int(match.group(1)))
    require(set(segments) == {0, 1, 2} and all(set(s) == {b'bufsz', b'mem', b'memsz'}
            for s in segments.values()), 'Incomplete ARM kernel allocation report')
    require(counts == {3}, 'Unexpected ARM kernel segment count')

    return segments


def parse_layout(lines, label):
    rows = set()
    for line in lines:
        if not re.match(rb'^' + label + rb'\s*:', line):
            continue
        match = re.fullmatch(label + rb'\s*:\s*address=(0x[0-9a-fA-F]+) '
                             rb'size=(0x[0-9a-fA-F]+)\s*', line)
        require(match is not None, 'Malformed ARM allocation layout')
        rows.add(match.groups())
    require(len(rows) == 1, 'Missing or conflicting ARM allocation layout')
    return tuple(int(value, 16) for value in rows.pop())


def audit_allocation(output, tree, iomem, raw_size, initrd_size):
    """Check the installed ARM kexec-tools allocation, not its command line."""
    require(len(output) <= 128 << 10, 'Oversized kernel allocation report')
    lines = output.splitlines()
    segments = parse_segments(lines)
    kernel = parse_layout(lines, b'Kernel')
    initrd = parse_layout(lines, b'Initrd')
    dtb = parse_layout(lines, b'DT')
    require(segments[0][b'bufsz'] == raw_size and kernel[0] == segments[0][b'mem'] and
            kernel[1] >= segments[0][b'memsz'] and
            initrd == (segments[1][b'mem'], segments[1][b'bufsz']) and initrd[1] == initrd_size and
            dtb == (segments[2][b'mem'], segments[2][b'bufsz']) and dtb[1] >= len(tree),
            'ARM allocation does not match candidate payloads')
    ram = [(int(a, 16), int(b, 16) + 1) for a, b in re.findall(
           r'^([0-9a-fA-F]+)-([0-9a-fA-F]+) : System RAM$', iomem, re.M)]
    verify_reservations(tree)
    reserved = reserved_ranges(tree)

    def extent(start, size):
        end = start + size
        require(0 < size and 0 <= start < end <= 1 << 32, 'Invalid ARM kernel memory extent')
        require(any(a <= start and end <= b for a, b in ram), 'Kernel allocation outside system RAM')
        require(all(end <= a or b <= start for a, b in reserved), 'Kernel allocation overlaps reserved firmware RAM')
        return start, end

    ranges = []
    for index in range(3):
        segment = segments[index]
        require(0 < segment[b'bufsz'] <= segment[b'memsz'], 'Invalid ARM kernel segment size')
        ranges.append(extent(segment[b'mem'], segment[b'memsz']))
    workspace = extent(*kernel)
    # The kernel segment itself is inside its decompression workspace by design.
    # Initramfs and FDT must be outside the entire workspace, not just the raw zImage.
    for index, (start, end) in enumerate(ranges):
        require(all(end <= a or b <= start for a, b in ranges[index + 1:]), 'Overlapping kernel segments')
        if index:
            require(end <= workspace[0] or workspace[1] <= start, 'Kernel workspace overlaps payload')


def loaded_kernel():
    state = Path('/sys/kernel/kexec_loaded').read_text().strip()
    require(state in ('0', '1'), 'Unknown kernel load state')
    return state == '1'


def load_kernel(directory, tree, args, mount=Path('/mnt/UDISK')):
    try:
        result = subprocess.run(['kexec', '--debug', '--load', '--type=zImage',
                                 '--dtb=' + str(directory / 'board.dtb'),
                                 '--initrd=' + str(directory / 'installer.cpio.gz'),
                                 '--command-line=' + ' '.join(args), str(directory / 'zImage')],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        require(result.returncode == 0 and loaded_kernel(), 'Candidate kernel not loaded')
        try:
            audit_allocation(result.stdout, tree, Path('/proc/iomem').read_text(),
                             (directory / 'zImage').stat().st_size, (directory / 'installer.cpio.gz').stat().st_size)
        except (OSError, ValueError):
            append_upgrade_log('Candidate kernel allocation rejected: unsafe or unverified memory placement', mount)
            raise
    except Exception:
        # No candidate may remain armed after a rejected allocation. Never log
        # the raw debug output or subprocess arguments (they may contain identity).
        try:
            try:
                pending = loaded_kernel()
            except (OSError, ValueError):
                pending = True
            if pending:
                result = subprocess.run(['kexec', '--unload'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                require(result.returncode == 0 and not loaded_kernel(), 'Could not unload rejected kernel')
        except Exception:
            raise ValueError('Could not verify rejected kernel was unloaded') from None
        raise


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
    require(not any(arg.startswith(('k2_maintenance=', 'k2_update_trial=', 'k2_hw=', 'k2_archive=')) for arg in args), 'Pending firmware upgrade')
    outer = Path('/.k2-slot')
    device = Path(roots[0].split('=', 1)[1])
    require(outer.is_mount() and outer.stat().st_dev == device.stat().st_rdev,
            'Active overlay mount disagrees with boot arguments')
    require(not loaded_kernel(), 'Another kernel is loaded')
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
    load_kernel(directory, tree, args, archive.parent.parent)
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
