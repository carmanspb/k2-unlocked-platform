#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Disable build-directory RPATHs in the pinned libnl libtool configuration."""
from pathlib import Path
import stat
import sys


def configure(path):
    info = path.lstat()
    if path.name != 'libtool' or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Expected a regular generated libnl libtool file')
    data = path.read_bytes()
    before = b'hardcode_libdir_flag_spec="\\$wl-rpath \\$wl\\$libdir"'
    fallback = b'runpath_var=LD_RUN_PATH'
    rows = data.splitlines(keepends=True)
    if (sum(row.rstrip(b'\r\n') == before for row in rows) != 2 or
            sum(row.rstrip(b'\r\n') == fallback for row in rows) != 1):
        raise ValueError('Pinned libnl libtool RPATH configuration changed')
    replacements = {before: b'hardcode_libdir_flag_spec=""\n', fallback: b'runpath_var=\n'}
    path.write_bytes(b''.join(replacements.get(row.rstrip(b'\r\n'), row) for row in rows))


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('Expected the generated libnl libtool path')
    configure(Path(sys.argv[1]))
