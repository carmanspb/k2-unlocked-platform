# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Shared build-host private-input validation; no device or network access."""
import os
from pathlib import Path
import re
import stat
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def require(value, message):
    if not value:
        raise ValueError(message)


def private_output(path):
    path = Path(path).absolute()
    require(not path.is_symlink() and not any(p.is_symlink() for p in path.parents), 'Private output cannot use symlink parents')
    # An empty mount-point placeholder is not Git metadata. Files (including
    # worktree gitdir pointers), links and populated metadata remain excluded.
    def git_metadata(parent):
        marker = parent / '.git'
        return marker.is_symlink() or marker.is_file() or (marker.is_dir() and any(marker.iterdir()))
    require(not path.resolve().is_relative_to(ROOT) and not any(git_metadata(p) for p in (path, *path.parents)),
            'Private credentials and images must remain outside Git checkouts')
    return path


def private_read(path, limit):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and
            stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1, 'Private input must be an owned 0600 regular file')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(fd)
        require(stat.S_ISREG(opened.st_mode) and opened.st_uid == os.geteuid() and
                stat.S_IMODE(opened.st_mode) == 0o600 and opened.st_nlink == 1 and
                0 < opened.st_size <= limit, 'Invalid private input size, ownership or type')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            data = stream.read(limit + 1)
        require(len(data) == opened.st_size, 'Private input changed while reading')
        return data
    finally:
        os.close(fd)


def password_hash(password):
    require(isinstance(password, str) and 8 <= len(password.encode()) <= 128 and
            not any(char in password for char in '\x00\r\n'), 'Provide an SSH password of 8 to 128 UTF-8 bytes')
    result = subprocess.run(['openssl', 'passwd', '-6', '-stdin'], input=password.encode() + b'\n',
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=10).stdout
    require(valid_password_hash(result), 'Invalid generated SSH password hash')
    return result


def valid_password_hash(data):
    return re.fullmatch(rb'\$6\$[./A-Za-z0-9]{1,16}\$[./A-Za-z0-9]{86}\n', data) is not None
