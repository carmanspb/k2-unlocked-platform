# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Read the Platform version and verify the source identity for versioned builds."""
import os
import re
import subprocess


def checked_version(version):
    if not re.fullmatch(r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}(?:-(?:alpha|beta|rc)\.[1-9][0-9]*)?', version):
        raise ValueError('Expected a Platform version such as 0.1.0-alpha.1')
    return version


def platform_version(root, *, override=None):
    version = override if override is not None else os.environ.get('K2_PLATFORM_RELEASE_VERSION')
    if version:
        return checked_version(version)
    if (root / '.git').exists():
        tag = subprocess.run(['git', '-C', str(root), 'describe', '--tags', '--abbrev=0', '--match', 'v[0-9]*'],
                             capture_output=True, text=True, timeout=10)
        if tag.returncode == 0:
            return checked_version(tag.stdout.strip().removeprefix('v'))
    initial = os.environ.get('K2_INITIAL_PLATFORM_VERSION')
    if initial:
        return checked_version(initial)
    raise ValueError('Set K2_PLATFORM_RELEASE_VERSION or K2_INITIAL_PLATFORM_VERSION when no Platform release tag is available')


def component_version(root, component):
    """Resolve the selected stable component identity without a tracked VERSION file."""
    variable = 'K2_' + component.upper() + '_VERSION'
    version = os.environ.get(variable)
    if not version and (root / '.git').exists():
        prefix = component + '-v'
        result = subprocess.run(['git', '-C', str(root), 'describe', '--tags', '--abbrev=0',
                                 '--match', prefix + '[0-9]*', '--exclude', '*-alpha.*', '--exclude', '*-beta.*'], capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            version = result.stdout.strip().removeprefix(prefix)
    version = version or os.environ.get('K2_INITIAL_' + component.upper() + '_VERSION')
    if not version or '-' in version:
        raise ValueError(f'Set {variable} or K2_INITIAL_{component.upper()}_VERSION to a stable version')
    return checked_version(version)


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


def kernel_release(linux, version, profile):
    suffix = '-test' if profile == 'minimal-ssh' else ''
    result = linux + '-k2unlocked-' + version + suffix
    if len(result.encode('ascii')) > 64:
        raise ValueError('Kernel release exceeds Linux’s 64-byte limit')
    return result
