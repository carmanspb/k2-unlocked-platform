# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Build a standalone installer and export existing firmware licenses."""
from pathlib import Path, PurePosixPath
import tarfile
import shutil

ROOT = Path(__file__).resolve().parents[3]
README_TEXT = (
    '# K2 Unlocked firmware\n\n'
    'Run `python3 k2-install.py --hardware-report` to inspect hardware without installing or rebooting.\n'
    'During a full K2 Unlocked trial this also checks Wi-Fi driver binding and association.\n'
    'Run `python3 k2-install.py` to choose a trial or permanent installation.\n'
    'After accepting the installed default and rebooting normally, run `python3 k2-cleanup.py` to remove installation files.\n'
    'Run `python3 k2-switch.py` to view the installed systems and choose the default boot slot.\n'
    'Full firmware restores the switcher at startup at `/mnt/UDISK/.k2-unlocked/tools/k2-switch.py`.\n'
)
MODULES = ('shared/baseline.py', 'shared/pair_storage.py', 'shared/pair_transaction.py',
           'shared/stock_helpers.py', 'platform/slot-trial/stock_wifi.py', 'platform/slot-trial/installation_files.py')


def installer_source(root=ROOT):
    return _installer_source(root, switch_source(root))


def switch_source(root=ROOT):
    installer = _installer_source(root)
    return f'BUNDLED_INSTALLER_SOURCE = {installer!r}\n' + (root / 'platform/slot-trial/k2-switch.py').read_text()


def cleanup_source(root=ROOT):
    installer = _installer_source(root)
    return f'BUNDLED_INSTALLER_SOURCE = {installer!r}\n' + (root / 'platform/slot-trial/k2-cleanup.py').read_text()


def _installer_source(root, switcher=None):
    header = ['#!/usr/bin/env python3', '# Generated from Platform installer and qualified shared helpers.',
              'import sys as _sys', 'import types as _types']
    for path in MODULES:
        name = Path(path).stem
        source = (root / path).read_text()
        header.extend((f'_module = _types.ModuleType({name!r})',
                       f'_sys.modules[{name!r}] = _module',
                       f'exec(compile({source!r}, {path!r}, "exec"), _module.__dict__)'))
    header.append(f'BUNDLED_BOOT_SOURCE = {(root / "platform/update/boot-selection").read_text()!r}')
    header.append(f'BUNDLED_BOOT_TEMPLATE = {(root / "compatibility-check/runtime/stock-boot-template").read_text().strip()!r}')
    if switcher is not None:
        header.append(f'BUNDLED_SWITCH_SOURCE = {switcher!r}')
        header.append(f'BUNDLED_CLEANUP_SOURCE = {cleanup_source(root)!r}')
    return '\n'.join(header) + '\n' + (root / 'platform/slot-trial/k2-install.py').read_text()


def export_licenses(rootfs, destination):
    destination.mkdir()
    with tarfile.open(rootfs) as archive:
        for item in archive:
            path = PurePosixPath(item.name.removeprefix('./'))
            prefixes = (('usr', 'share', 'licenses'), ('usr', 'licenses'), ('usr', 'licences'))
            prefix = next((value for value in prefixes if path.parts[:len(value)] == value), None)
            if prefix is None or not item.isfile():
                continue
            relative = Path(*path.parts[len(prefix):])
            if not relative.parts or '..' in relative.parts:
                raise ValueError('Unsafe firmware license path')
            output = destination / relative
            output.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(item) as source, output.open('xb') as target:
                shutil.copyfileobj(source, target)
