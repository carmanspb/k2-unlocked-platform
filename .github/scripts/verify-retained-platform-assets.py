"""Prevent forced rebuilds from replacing immutable Platform version bytes."""

import hashlib
import json
from pathlib import Path
import shutil
import sys


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify(original, rebuilt):
    name = 'distribution-assets.json'
    retained = json.loads((original / name).read_text())
    current = json.loads((rebuilt / name).read_text())
    if (retained.get('release_required') is not False or current.get('release_required') is not False
            or retained['platform_version'] != current['platform_version']
            or retained['source_revision'] != current['source_revision']):
        raise ValueError('Forced unchanged build must retain the exact selected Platform identity')
    expected = {path.name for path in original.iterdir()}
    actual = {path.name for path in rebuilt.iterdir()}
    if expected != actual:
        raise ValueError('Forced unchanged build changed the complete release asset inventory')
    for asset in sorted(expected - {name}):
        before, after = original / asset, rebuilt / asset
        if not before.is_file() or before.is_symlink() or not after.is_file() or after.is_symlink():
            raise ValueError('Retained Platform assets must remain regular files')
        if checksum(before) != checksum(after):
            raise ValueError(f'Forced rebuild changed immutable Platform asset bytes: {asset}')
    # Preserve the original qualification and build sources after proving byte identity.
    shutil.copyfile(original / name, rebuilt / name)


if __name__ == '__main__':
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
