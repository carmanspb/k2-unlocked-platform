"""Install the checksum-pinned, selected GStreamer runtime from Alpine APKs."""
import json
import shutil
from pathlib import Path, PurePosixPath
import posixpath
import tarfile

from build_cache import cached


def checked_path(name):
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts or not name.startswith(('usr/lib/', 'usr/bin/', 'usr/libexec/gstreamer-1.0/')):
        raise ValueError('Unsafe media runtime path: ' + name)
    return path


def install_package(archive, package, target):
    wanted = package['files']
    if len(set(wanted)) != len(wanted):
        raise ValueError('Duplicate media runtime file')
    with tarfile.open(archive) as stream:
        members = stream.getmembers()
        for name in wanted:
            checked_path(name)
            matches = [member for member in members if member.name == name]
            if len(matches) != 1:
                raise ValueError('Missing or duplicate media archive member: ' + name)
            install_member(stream, matches[0], target, wanted)


def install_member(stream, member, target, wanted):
    path = target / member.name
    if path.exists() or path.is_symlink():
        raise ValueError('Media runtime would overwrite an existing file: ' + member.name)
    for parent in path.relative_to(target).parents:
        if (target / parent).is_symlink():
            raise ValueError('Media runtime parent is a symlink')
    path.parent.mkdir(parents=True, exist_ok=True)
    if member.issym():
        destination = posixpath.normpath(posixpath.join(posixpath.dirname(member.name), member.linkname))
        if destination not in wanted or member.linkname.startswith('/'):
            raise ValueError('Media library link escapes the selected runtime')
        path.symlink_to(member.linkname)
    elif member.isfile() and member.size <= 16 << 20:
        with stream.extractfile(member) as source, path.open('xb') as output:
            output.write(source.read())
        path.chmod(member.mode & 0o755)
    else:
        raise ValueError('Unsupported media runtime member')


def install_runtime(target, lock_path, cache, fetch=False):
    lock = json.loads(lock_path.read_text())
    if lock.get('schema') != 1 or lock.get('arch') != 'armv7':
        raise ValueError('Unsupported media runtime lock')
    for package in lock['packages']:
        install_package(cached(package, cache, fetch), package, target)
    metadata = target / 'usr/share/k2-unlocked/media-runtime.json'
    metadata.parent.mkdir(parents=True, exist_ok=True)
    notices = Path(__file__).resolve().parents[2] / 'rootfs/profiles/system/media-licenses'
    shutil.copytree(notices, target / 'usr/share/licenses/k2-media-runtime')
    metadata.write_text(json.dumps(lock, indent=2) + '\n')
    return lock
