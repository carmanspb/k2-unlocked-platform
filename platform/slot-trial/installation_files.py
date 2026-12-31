# SPDX-License-Identifier: GPL-3.0-only
"""Inventory manual-installation files and remove them only on explicit request."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import tempfile

PACKAGE_FILES = {'boot.img', 'rootfs.ext4', 'manifest.json', 'k2-install.py',
                 'k2-switch.py', 'k2-cleanup.py', 'README.md'}
LIMIT = 2 * 1024 * 1024
DOWNLOAD_MARKER = b'k2-unlocked-install-download-v1\n'


def require(value, message):
    if not value:
        raise ValueError(message)


def sync(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def directory(path, create=False, mode=0o700):
    if create:
        path.mkdir(mode=mode, exist_ok=True)
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o022
            and not any(parent.is_symlink() for parent in path.parents), 'Unsafe installation directory: ' + str(path))


@contextmanager
def locked(path):
    directory(path)
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('Another installation or update operation is running') from error
        yield
    finally:
        os.close(descriptor)


@contextmanager
def staging(workspace):
    with tempfile.TemporaryDirectory(prefix='.download-tool-', dir=workspace) as name:
        path = Path(name)
        marker = path / '.download-owner'
        with marker.open('xb') as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(DOWNLOAD_MARKER)
            stream.flush()
            os.fsync(stream.fileno())
        sync(path)
        yield path


def download_workspaces(workspace, record):
    downloads = []
    for path in workspace.glob('.download-*'):
        directory(path)
        marker = path / '.download-owner'
        if marker.exists() or marker.is_symlink():
            fingerprint(marker, metadata_only=True)
            require(marker.stat().st_size == len(DOWNLOAD_MARKER) and marker.read_bytes() == DOWNLOAD_MARKER,
                    'Unknown installation download workspace')
        else:
            require(record['phase'] == 'cleaning' and path.name in record.get('downloads', [])
                    and not any(path.iterdir()), 'Unrecognized download workspace; files were kept')
        for child in path.rglob('*'):
            directory(child) if child.is_dir() and not child.is_symlink() else fingerprint(child, metadata_only=True)
        downloads.append(path)
    return downloads


def remove_download(path):
    marker = path / '.download-owner'
    entries = [child for child in path.rglob('*') if child != marker]
    for child in sorted(entries, key=lambda item: len(item.parts), reverse=True):
        child.rmdir() if child.is_dir() else child.unlink()
        sync(child.parent)
    if marker.exists():
        marker.unlink()
        sync(path)
    path.rmdir()
    sync(path.parent)


def fingerprint(path, metadata_only=False):
    digest = hashlib.sha256()
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1
                and not info.st_mode & 0o022, 'Unsafe installation file: ' + str(path))
        if metadata_only:
            return None
        for block in iter(lambda: stream.read(128 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def receipt_directory(udisk, create=True):
    path = udisk
    for name, mode in (('.k2-unlocked', 0o711), ('system', 0o711), ('platform', 0o700), ('installation', 0o700)):
        path = path / name
        directory(path, create=create, mode=mode)
    return path


def load(path):
    fingerprint(path, metadata_only=True)
    require(path.stat().st_size <= LIMIT, 'Installation receipt exceeds its size limit')
    value = json.loads(path.read_text())
    require(isinstance(value, dict) and value.get('schema') == 1, 'Invalid installation receipt')
    return value


def save(path, value):
    data = (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()
    require(len(data) <= LIMIT, 'Installation inventory exceeds its size limit')
    pending = path.with_name('.receipt-next')
    if pending.exists() or pending.is_symlink():
        fingerprint(pending)
        pending.unlink()
    with pending.open('xb') as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    if path.exists() or path.is_symlink():
        fingerprint(path)
    pending.replace(path)
    sync(path.parent)


def package_paths(package):
    directory(package)
    entries = list(package.rglob('*'))
    require(len(entries) <= 8192, 'Installation package has too many entries')
    for path in entries:
        relative = path.relative_to(package)
        if path.is_dir() and not path.is_symlink():
            require(relative.parts[0] == 'licenses', 'Unexpected installation directory: ' + str(relative))
            directory(path)
        else:
            require(relative.as_posix() in PACKAGE_FILES or relative.parts[0] == 'licenses',
                    'Unexpected installation file: ' + str(relative))
            fingerprint(path, metadata_only=True)
    return entries


def prepare(udisk, package, manifest, target):
    workspace = udisk / 'k2-unlocked/installation'
    require(package == workspace / 'package', 'Use the managed installation/package folder before installing')
    entries = package_paths(package)
    files = {path.relative_to(package).as_posix(): fingerprint(path) for path in entries if path.is_file()}
    require(PACKAGE_FILES <= files.keys(), 'Installation package is missing the cleanup tool or required files')
    require(all(files.get(name) == digest for name, digest in manifest['files'].items()), 'Package payload changed')
    launcher = workspace / 'setup.py'
    record = dict(schema=1, phase='preparing', target_slot=target, source_slot='B' if target == 'A' else 'A', kernel_release=manifest['kernel_release'],
                  manifest_sha256=files['manifest.json'], files=files,
                  setup_sha256=fingerprint(launcher) if launcher.exists() or launcher.is_symlink() else None)
    receipt = receipt_directory(udisk) / 'receipt.json'
    if receipt.exists() or receipt.is_symlink():
        previous = load(receipt)
        require(previous.get('phase') == 'cleaned' or (previous.get('phase') in ('preparing', 'installed') and
                previous.get('files') == files and previous.get('target_slot') == target),
                'Previous installation still needs cleanup or recovery')
    save(receipt, record)
    return receipt, record


def installed(receipt, record):
    save(receipt, dict(record, phase='installed'))


@contextmanager
def update_guard(udisk):
    update = udisk / '.k2-unlocked/update'
    if not update.exists() and not update.is_symlink():
        yield
        return
    directory(update)
    with locked(update):
        for path in update.iterdir():
            require(path.name in ('pending', 'reports') and path.is_dir(), 'Firmware upgrade or recovery is pending')
            directory(path)
            require(path.name != 'pending' or not any(path.iterdir()), 'A firmware upgrade is staged')
        yield


def validate_cleanup(package, record):
    expected = record['files']
    require(isinstance(expected, dict) and len(expected) <= 8192, 'Invalid installation inventory')
    for name in expected:
        path = PurePosixPath(name)
        require(not path.is_absolute() and '..' not in path.parts and path.as_posix() == name,
                'Unsafe installation inventory path')
    entries = package_paths(package)
    current = {path.relative_to(package).as_posix(): path for path in entries if path.is_file()}
    require(current.keys() <= expected.keys(), 'Unrecognized installation files must be preserved')
    require(record['phase'] == 'cleaning' or current.keys() == expected.keys(), 'Installation package is incomplete')
    for name, path in current.items():
        require(fingerprint(path) == expected[name], 'Installation file changed: ' + name)
    return entries


def remove_files(udisk, workspace, receipt, record):
    package = workspace / 'package'
    entries = validate_cleanup(package, record) if package.exists() or package.is_symlink() else []
    require(entries or record['phase'] == 'cleaning', 'Installation package is missing')
    launcher = workspace / 'setup.py'
    # A newly downloaded launcher is not covered by this receipt. Keep it,
    # but allow the verified old package to be removed for reinstallation.
    owned_launcher = ((launcher.exists() or launcher.is_symlink()) and
                      fingerprint(launcher) == record.get('setup_sha256'))
    downloads = download_workspaces(workspace, record)
    require({p.name for p in workspace.iterdir()} <= {'package', 'setup.py', *(path.name for path in downloads)},
            'Unexpected installation workspace content')
    record['downloads'] = [path.name for path in downloads]
    record['phase'] = 'cleaning'
    save(receipt, record)
    for path in downloads:
        remove_download(path)
    for path in sorted(entries, key=lambda item: len(item.parts), reverse=True):
        path.rmdir() if path.is_dir() else path.unlink()
        sync(path.parent)
    if package.exists():
        package.rmdir()
    if (owned_launcher and (launcher.exists() or launcher.is_symlink()) and
            fingerprint(launcher) == record.get('setup_sha256')):
        launcher.unlink()
    if launcher.exists():
        print('Kept the setup launcher that was not recorded by this installation.', flush=True)
    sync(workspace)
    if not any(workspace.iterdir()):
        workspace.rmdir()
        sync(workspace.parent)
    save(receipt, {key: value for key, value in dict(record, phase='cleaned').items()
                   if key not in ('files', 'setup_sha256', 'downloads')})


def cleanup(udisk, layout, command_line, kernel, *, discard=False, clear_trial=None):
    receipt = receipt_directory(udisk, create=False) / 'receipt.json'
    record = load(receipt)
    require(record.get('phase') in (('preparing', 'installed', 'cleaning', 'cleaned') if discard else
                                  ('installed', 'cleaning', 'cleaned')), 'Installation is not complete')
    selected = record.get('source_slot') if discard else record.get('target_slot')
    require(layout['normal_slot'] == layout['running_slot'] == selected,
            'Boot normally into the installed K2 Unlocked default before cleaning up')
    require(not any(arg.startswith('k2_dev_origin=') for arg in command_line.split())
            and (discard or kernel == record.get('kernel_release')), 'Reboot normally into the installed kernel before cleaning up')
    trial = udisk / '.k2-unlocked-minimal-trial'
    with update_guard(udisk):
        if clear_trial is not None:
            clear_trial()
        if trial.exists() or trial.is_symlink():
            directory(trial)
            require(not any(trial.iterdir()), 'One-time boot recovery is pending')
        if trial.exists():
            trial.rmdir()
            sync(udisk)
        if record['phase'] == 'cleaned':
            return
        workspace = udisk / 'k2-unlocked/installation'
        if workspace.exists() or workspace.is_symlink():
            with locked(workspace):
                remove_files(udisk, workspace, receipt, record)
        else:
            require(record['phase'] == 'cleaning', 'Installation workspace is missing')
            save(receipt, {key: value for key, value in dict(record, phase='cleaned').items()
                           if key not in ('files', 'setup_sha256', 'downloads')})
