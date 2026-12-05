# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Select root-owned files from the verified Platform Services package."""
import json
import os
from pathlib import Path
import tarfile

from rootfs_layers import ROOT, digest

LOCK = ROOT / 'platform/rootfs/profiles/system/platform-services.lock.json'
SPLASH = 'k2-bootsplash'
DEVELOPER_SERVICES = ('k2-system', 'k2-data-layout', 'k2-network', 'k2-dev-wifi')
SPLASH_ASSET = 'usr/share/k2-unlocked/boot-splash.gif'
DATA_LAYOUT = 'etc/k2-unlocked/data-layout.json'


def service_digest(package):
    metadata = Path(os.environ['K2_PLATFORM_SERVICES_METADATA']) if 'K2_PLATFORM_SERVICES_METADATA' in os.environ else LOCK
    expected = json.loads(metadata.read_text())['sha256']
    if digest(package) != expected:
        raise ValueError('Platform Services package does not match the selected SHA-256')
    return expected


def service_files(package, services):
    """Read only the files selected for the image, without extracting the package."""
    service_digest(package)
    required = {f'{prefix}/{service}': 0o755 for service in services
                for prefix in ('etc/init.d', 'usr/sbin')}
    if SPLASH in services:
        required[SPLASH_ASSET] = 0o644
    if 'k2-data-layout' in services:
        required[DATA_LAYOUT] = 0o644
    optional = {f'etc/conf.d/{service}': 0o644 for service in services}
    files = {}
    with tarfile.open(package, 'r:gz') as archive:
        for item in archive:
            name = item.name.removeprefix('./')
            if name not in required and name not in optional:
                continue
            if (name in files or not item.isfile() or (item.uid, item.gid) != (0, 0)
                    or item.mode != (required | optional)[name]):
                raise ValueError(f'Unexpected Platform Services member: {name}')
            files[name] = (archive.extractfile(item).read(), item.mode)
    if missing := required.keys() - files.keys():
        raise ValueError('Platform Services package is missing: ' + ', '.join(sorted(missing)))
    return files


def install_service_files(target, files):
    for name, (contents, mode) in files.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as stream:
            stream.write(contents)
        path.chmod(mode)
