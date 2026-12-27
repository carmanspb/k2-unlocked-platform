# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Install the exact Wi-Fi module dependency closure from the shared kernel."""
import hashlib
import json
from pathlib import PurePosixPath
import tarfile

DRIVERS = ('brcmfmac', 'brcmfmac-wcc', 'aic8800_bsp', 'aic8800_fdrv')
LIMIT = 8 * 1024 * 1024


def module_members(bundle, prefix):
    members = {}
    for member in bundle:
        name = member.name.removeprefix('./')
        if name.startswith(prefix) and member.isfile():
            path = name[len(prefix):]
            if not path or '..' in PurePosixPath(path).parts or path.startswith('/') or path in members:
                raise ValueError('Unsafe or duplicate module archive path')
            members[path] = member
    return members


def install(tree, kernel, release):
    archive = kernel / 'modules.tar'
    manifest = json.loads((kernel / 'manifest.json').read_text())
    with archive.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != manifest['files']['modules.tar']:
            raise ValueError('Module archive differs from shared kernel manifest')
    with tarfile.open(archive) as bundle:
        prefix = f'lib/modules/{release}/'
        members = module_members(bundle, prefix)
        def contents(path):
            return bundle.extractfile(members[path]).read()

        dependencies = {}
        for line in contents('modules.dep').decode().splitlines():
            path, separator, rest = line.partition(':')
            if not separator or path not in members or path in dependencies:
                raise ValueError('Invalid modules.dep')
            dependencies[path] = rest.split()
        by_name = {PurePosixPath(path).stem: path for path in dependencies}
        selected = set()
        def include(path):
            if path in selected:
                return
            if path not in dependencies:
                raise ValueError('Missing Wi-Fi module dependency: ' + path)
            selected.add(path)
            for dep in dependencies[path]:
                include(dep)
        for name in DRIVERS:
            include(by_name[name])
        if sum(members[path].size for path in selected) > LIMIT:
            raise ValueError('Wi-Fi modules exceed the diagnostic budget')
        destination = tree / prefix
        destination.mkdir(parents=True, exist_ok=True)
        for path in sorted(selected):
            target = destination / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(contents(path))
        (destination / 'modules.dep').write_text(''.join(
            path + ': ' + ' '.join(dependencies[path]) + '\n' for path in sorted(selected)))
        # Only explicit named modules are loaded by the trial, plus the WCC
        # subdriver requested by brcmfmac. Never auto-probe unrelated aliases.
        (destination / 'modules.alias').write_text('')
        (destination / 'modules.softdep').write_text('')
        return {path: hashlib.sha256(contents(path)).hexdigest() for path in sorted(selected)}
