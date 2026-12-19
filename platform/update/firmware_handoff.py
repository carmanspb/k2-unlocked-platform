"""Executed from private RAM only after K2 System verifies the installer."""
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import time
import zipfile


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


def load(directory, archive, digest):
    with archive.open('rb') as stream:
        require(hashlib.file_digest(stream, 'sha256').hexdigest() == digest, 'Firmware ZIP changed')
        with zipfile.ZipFile(stream) as package:
            require(package.getinfo('boot.img').file_size == 16 << 20, 'Wrong boot size')
            (directory / 'zImage').write_bytes(kernel_image(package.read('boot.img')))
    args = Path('/proc/cmdline').read_text().split()
    roots = [arg for arg in args if arg.startswith('root=')]
    require(roots in (['root=/dev/mmcblk0p6'], ['root=/dev/mmcblk0p7']), 'Ambiguous source slot')
    require(not any(arg.startswith(('k2_maintenance=', 'k2_update_trial=')) for arg in args), 'Pending update')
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
    # Preserve the qualified board and the secure firmware reservations across kexec.
    verify_reservations(tree)
    (directory / 'board.dtb').write_bytes(tree)
    subprocess.run(['kexec', '--load', '--type=zImage', '--dtb=' + str(directory / 'board.dtb'),
                    '--initrd=' + str(directory / 'installer.cpio.gz'), '--command-line=' + ' '.join(args),
                    str(directory / 'zImage')], check=True)


def execute():
    frozen = '/.k2-slot'
    readonly = []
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


if __name__ == '__main__':
    import sys
    if sys.argv[1:] == ['execute']:
        execute()
    else:
        load(Path(__file__).parent, Path(sys.argv[1]), sys.argv[2])
