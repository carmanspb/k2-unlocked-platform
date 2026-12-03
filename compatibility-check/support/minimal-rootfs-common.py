# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Shared artifact and extraction guards for minimal rootfs assembly/VM checks."""
import hashlib
import tarfile

def checked(folder, manifest, name, nested=False):
    path = folder / name
    expected = manifest['artifacts'][name]['sha256'] if nested else manifest['files'][name]
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError('VM input checksum mismatch: ' + name)
    return path


def root_filter(member, destination):
    # devtmpfs supplies nodes in the guest. Never create host device nodes.
    if member.ischr() or member.isblk() or member.isfifo():
        return None
    if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
        raise ValueError('Unsupported rootfs entry')
    return tarfile.tar_filter(member, destination).replace(uid=None, gid=None, uname=None, gname=None)



def safe_target(root, relative):
    """Keep post-extraction writes inside the scratch tree despite skeleton links."""
    target = root / relative
    if target.is_symlink() or not target.resolve().is_relative_to(root.resolve()):
        raise ValueError('Rootfs output path escapes scratch tree or is a symlink')
    return target
