# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Read the Platform version and verify the source identity for versioned builds."""
import re
import subprocess


def platform_version(root, *, override=None):
    version = override if override is not None else (root / 'platform/VERSION').read_text().strip()
    if not re.fullmatch(r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}(?:-(?:alpha|beta|rc)\.[1-9][0-9]*)?', version):
        raise ValueError('Expected a Platform version such as 0.1.0-alpha.1')
    return version


def identity(root, mode):
    version = platform_version(root)

    def git(*args):
        return subprocess.check_output(['git', '-C', str(root), *args], text=True, timeout=10).strip()

    if git('status', '--porcelain'):
        raise ValueError('Versioned builds require a clean Platform checkout')
    revision = git('rev-parse', 'HEAD')
    if mode == 'release' and 'v' + version not in git('tag', '--points-at', revision).splitlines():
        raise ValueError('Release builds require the exact v' + version + ' tag at HEAD')
    return {'platform_version': version, 'build_mode': mode, 'source_revision': revision}


def kernel_release(linux, record, profile):
    suffix = '-test' if profile == 'minimal-ssh' else ''
    result = linux + '-k2unlocked-' + record['platform_version'] + suffix
    if len(result.encode('ascii')) > 64:
        raise ValueError('Kernel release exceeds Linux’s 64-byte limit')
    return result
