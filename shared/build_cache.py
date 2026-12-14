# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Cache checksum-pinned inputs for host builds."""

import hashlib
import http.client
from pathlib import Path
import shutil
import ssl
import tempfile
import time
import urllib.error
import urllib.request


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def download(url, output):
    delays = (1, 3)
    for attempt in range(len(delays) + 1):
        try:
            with urllib.request.urlopen(url, timeout=60) as response:
                shutil.copyfileobj(response, output, 1024 * 1024)
            return
        except (urllib.error.URLError, http.client.HTTPException, ConnectionError,
                TimeoutError, ssl.SSLError) as error:
            if isinstance(error, urllib.error.HTTPError) and error.code not in {408, 429, 500, 502, 503, 504}:
                raise
            if attempt == len(delays):
                raise
            output.seek(0)
            output.truncate()
            time.sleep(delays[attempt])


def cached(item, cache, fetch):
    name = item['file']
    if not name or Path(name).name != name or name in ('.', '..'):
        raise ValueError('Invalid cache input filename')
    path = cache / name
    if path.is_symlink():
        raise ValueError('Cache input must not be a symlink')
    if path.is_file() and digest(path) == item['sha256']:
        return path
    if fetch and (not path.exists() or path.is_file()):
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=cache, prefix='.download-', delete=False) as output:
                temporary = Path(output.name)
                download(item['url'], output)
            if digest(temporary) != item['sha256']:
                raise ValueError('Downloaded input checksum mismatch: ' + name)
            temporary.replace(path)
        except (urllib.error.URLError, http.client.HTTPException, ConnectionError,
                TimeoutError, ssl.SSLError) as error:
            raise ValueError(f'Could not fetch pinned input {name}: {error}') from error
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    else:
        raise ValueError('Missing or checksum-mismatched input: ' + name)
    return path
