# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Deterministic kernel module artifacts shared by normal and restricted builds."""
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile

WIRELESS_MODULES = {'cfg80211.ko', 'brcmutil.ko', 'brcmfmac.ko',
                    'brcmfmac-wcc.ko', 'brcmfmac-cyw.ko', 'brcmfmac-bca.ko'}


def select_modules(obj, expected_names):
    order = (obj / 'modules.order').read_text().splitlines()
    if len(order) != len(set(order)):
        raise ValueError('Duplicate module order entry')
    selected = []
    installed_order = []
    for name in order:
        relative = Path(name)
        # Recent Kbuild writes object names here; installed modules.order uses
        # .ko names. Normalize before selecting payloads or invoking depmod.
        if relative.suffix == '.o':
            relative = relative.with_suffix('.ko')
        path = obj / relative
        if (relative.is_absolute() or '..' in relative.parts or relative.suffix != '.ko' or
                path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(obj.resolve())):
            raise ValueError('Unsafe or missing module order entry')
        if relative.as_posix() in installed_order:
            raise ValueError('Duplicate installed module order entry')
        installed_order.append(relative.as_posix())
        selected.append(path)
    if expected_names is not None and {p.name for p in selected} != expected_names:
        raise ValueError('Module order differs from required inventory')
    return selected, installed_order


def package_modules(obj, artifacts, expected_names=None, *, aic_source=None):
    paths = sorted(obj.rglob('*.ko'))
    if expected_names is not None and ({p.name for p in paths} != expected_names or len(paths) != len(expected_names)):
        raise ValueError('Unexpected module inventory')
    selected, installed_order = select_modules(obj, expected_names)
    release = (obj / 'include/config/kernel.release').read_text().strip()
    if not re.fullmatch(r'6\.18\.66(?:[-+][A-Za-z0-9._+-]+)?', release):
        raise ValueError('Invalid module release directory')
    if not shutil.which('depmod'):
        raise ValueError('Module packaging requires the host kmod depmod tool')
    with tempfile.TemporaryDirectory(prefix='k2-modules-', dir=artifacts) as directory:
        root = Path(directory)
        destination = root / 'lib/modules' / release
        for path in selected:
            target = destination / 'kernel' / path.relative_to(obj)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        for name in ('modules.builtin', 'modules.builtin.modinfo'):
            shutil.copyfile(obj / name, destination / name)
        (destination / 'modules.order').write_text(''.join('kernel/' + line + '\n' for line in installed_order))
        if aic_source is not None:
            builder = Path(__file__).resolve().parents[1] / 'external/aic8800/build.sh'
            subprocess.run([str(builder), str(aic_source), str(obj), str(root)], check=True)
        subprocess.run(['depmod', '-b', str(root), '-a', release], check=True)
        with tarfile.open(artifacts / 'modules.tar', 'w', format=tarfile.USTAR_FORMAT) as archive:
            for path in sorted(root.rglob('*')):
                if not path.is_file():
                    continue
                info = archive.gettarinfo(str(path), path.relative_to(root).as_posix())
                info.uid = info.gid = info.mtime = 0
                info.uname = info.gname = ''
                info.mode = 0o644
                with path.open('rb') as stream:
                    archive.addfile(info, stream)
