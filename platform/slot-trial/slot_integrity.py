"""Read-only verification of the Developer Boot SquashFS slot container."""
import hashlib
import os
import re
import shutil
import stat
import struct
import subprocess
import tempfile

MIB = 1024 * 1024
IMMUTABLE = ('base.squashfs', 'sbin/init')
DIRECTORIES = ('dev', 'lower', 'newroot', 'sbin', 'writable')
TOOLS = '/usr/sbin:/usr/bin:/sbin:/bin'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def tools_available():
    return all(shutil.which(name, path=TOOLS) for name in ('debugfs', 'e2fsck'))


def run_tool(name, args, descriptor, extra_fds=()):
    executable = shutil.which(name, path=TOOLS)
    require(executable is not None, f'{name} is required for read-only staged overlay verification')
    result = subprocess.run([executable, *args, f'/proc/self/fd/{descriptor}'],
                            pass_fds=(descriptor, *extra_fds), capture_output=True, text=True,
                            env=dict(os.environ, LC_ALL='C'), timeout=120)
    require(result.returncode == 0, f'{name} rejected the staged filesystem')
    if name == 'debugfs':
        lines = result.stderr.splitlines()
        require(not lines or (len(lines) == 1 and lines[0].startswith('debugfs ')),
                'debugfs could not read the staged filesystem')
    return result.stdout


def check_ext4(descriptor, size):
    superblock = os.pread(descriptor, 1024, 1024)
    require(len(superblock) == 1024, 'Truncated ext4 superblock')
    blocks, = struct.unpack_from('<I', superblock, 4)
    shift, = struct.unpack_from('<I', superblock, 24)
    require(superblock[56:58] == b'\x53\xef' and shift <= 2 and blocks << (10 + shift) == size,
            'Staged ext4 filesystem geometry differs')
    state, = struct.unpack_from('<H', superblock, 58)
    incompat, = struct.unpack_from('<I', superblock, 96)
    require(state & 1 and not state & 2 and not incompat & 4,
            'Staged ext4 filesystem is not clean; offline recovery is required')
    run_tool('e2fsck', ['-fn'], descriptor)


def listing(descriptor, directory):
    result = {}
    for line in run_tool('debugfs', ['-R', 'ls -p ' + directory], descriptor).splitlines():
        if not line:
            continue
        fields = line.split('/')
        require(len(fields) == 8 and fields[0] == fields[-1] == '',
                'Unexpected ext4 directory listing')
        _, inode, mode, uid, gid, name, size, _ = fields
        require(inode.isdecimal() and re.fullmatch('[0-7]{6}', mode) and uid.isdecimal() and gid.isdecimal(),
                'Invalid ext4 directory entry')
        # debugfs includes unused preallocated directory slots (not files).
        if inode == '0' and mode == '000000' and not name:
            continue
        require(inode != '0' and name and name not in result, 'Invalid or duplicate ext4 directory entry')
        result[name] = (int(mode, 8), int(uid), int(gid), int(size) if size.isdecimal() else None)
    return result


def directory_entry(entries, name):
    mode, uid, gid, _ = entries.get(name, (0, -1, -1, None))
    require(stat.S_ISDIR(mode) and uid == gid == 0, f'Invalid slot directory: {name}')


def file_size(entries, name, executable=False):
    mode, uid, gid, size = entries.get(name, (0, -1, -1, None))
    require(stat.S_ISREG(mode) and uid == gid == 0 and type(size) is int and size > 0 and
            (not executable or mode & 0o111),
            f'Invalid slot file: {name}')
    return size


def outer_layout(descriptor, manifest):
    entries = listing(descriptor, '/')
    expected = {'.', '..', 'lost+found', 'base.squashfs', 'writable.ext4', *DIRECTORIES}
    require(set(entries) == expected, 'Unexpected slot container entries')
    for name in ('.', '..', 'lost+found', *DIRECTORIES):
        directory_entry(entries, name)
    require(file_size(entries, 'base.squashfs') == manifest['compressed_bytes'],
            'Staged SquashFS size differs')
    require(file_size(entries, 'writable.ext4') == manifest['writable_image_bytes'],
            'Staged writable image size differs')
    for name in ('dev', 'lower', 'newroot', 'writable', 'lost+found'):
        require(set(listing(descriptor, '/' + name)) == {'.', '..'},
                f'Unexpected files in slot mountpoint: {name}')
    init = listing(descriptor, '/sbin')
    require(set(init) == {'.', '..', 'init'}, 'Unexpected slot init directory entries')
    directory_entry(init, '.')
    directory_entry(init, '..')
    require(file_size(init, 'init', executable=True) <= MIB, 'Slot init exceeds its size limit')
    return {'base.squashfs': manifest['compressed_bytes'], 'sbin/init': file_size(init, 'init', executable=True)}


def dump(descriptor, name, target, size):
    # The scratch file is anonymous: no pathname containing private writable
    # overlay contents survives interruption or process termination.
    target_fd = target.fileno()
    run_tool('debugfs', ['-R', f'dump /{name} /proc/self/fd/{target_fd}'],
             descriptor, (target_fd,))
    require(os.fstat(target_fd).st_size == size, f'Staged slot file size differs: {name}')
    target.seek(0)


def immutable_hashes(descriptor, sizes, scratch_root):
    hashes = {}
    for name in IMMUTABLE:
        with tempfile.TemporaryFile(dir=scratch_root) as target:
            dump(descriptor, name, target, sizes[name])
            if name == 'base.squashfs':
                require(target.read(4) == b'hsqs', 'Staged base is not SquashFS')
                target.seek(0)
            digest = hashlib.sha256()
            for chunk in iter(lambda: target.read(MIB), b''):
                digest.update(chunk)
            hashes[name] = digest.hexdigest()
    return hashes


def check_writable(descriptor, manifest, scratch_root):
    size = manifest['writable_image_bytes']
    with tempfile.TemporaryFile(dir=scratch_root) as target:
        dump(descriptor, 'writable.ext4', target, size)
        check_ext4(target.fileno(), size)
        entries = listing(target.fileno(), '/')
        require(set(entries) == {'.', '..', 'lost+found', 'upper', 'work'},
                'Unexpected writable overlay layout')
        for name in entries:
            directory_entry(entries, name)
        require(set(listing(target.fileno(), '/lost+found')) == {'.', '..'},
                'Writable overlay contains recovered files')


def verify_manifest(manifest):
    require(type(manifest.get('compressed_bytes')) is int and
            0 < manifest['compressed_bytes'] <= 160 * MIB and
            type(manifest.get('writable_image_bytes')) is int and manifest['writable_image_bytes'] == 128 * MIB,
            'Unsupported SquashFS overlay geometry')
    hashes = manifest.get('immutable_sha256')
    if hashes is not None:
        require(isinstance(hashes, dict) and set(hashes) == set(IMMUTABLE) and
                all(isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) for value in hashes.values()),
                'Invalid immutable component checksums')
    return hashes


def verify(descriptor, original_descriptor, size, manifest, scratch_root):
    """Inspect a qualified inactive slot without mounting or writing to it."""
    expected = verify_manifest(manifest)
    check_ext4(descriptor, size)
    sizes = outer_layout(descriptor, manifest)
    if expected is None:
        # Older reviewed images lack component digests; the caller has
        # already checked the complete source image against its manifest.
        require(original_descriptor is not None, 'Reviewed original slot image is required')
        original_sizes = outer_layout(original_descriptor, manifest)
        require(original_sizes == sizes, 'Staged immutable component geometry differs')
        expected = immutable_hashes(original_descriptor, original_sizes, scratch_root)
    actual = immutable_hashes(descriptor, sizes, scratch_root)
    require(actual == expected, 'Staged immutable SquashFS or slot init checksum differs')
    check_writable(descriptor, manifest, scratch_root)
