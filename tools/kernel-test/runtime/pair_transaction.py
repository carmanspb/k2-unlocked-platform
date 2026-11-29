"""Journaled pair staging/restoration for the kernel-test backend; no CLI or boot.

The caller must qualify payload formats, hardware and the recovery route before
staging. A fresh guard callback must validate identity, idle/zero targets,
factory geometry, normal selectors and mounted-device exclusions on every call.
No boot environment, controller, shared-data or partition-table writes occur here.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat

import pair_storage as storage


def require(value, message):
    storage.require(value, message)


def state_directory(path):
    path = Path(path).absolute()
    require(not path.is_symlink() and not any(parent.is_symlink() for parent in path.parents),
            'Unsafe transaction state path')
    info = path.stat()
    require(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700 and
            info.st_uid == os.geteuid(), 'Transaction state must be private and owned')
    return path


def discard_pending(state, name=None):
    state = state_directory(state)
    require(name is None or re.fullmatch(r'[a-z][A-Za-z0-9.-]*', name), 'Invalid pending transaction name')
    paths = [state / ('.kernel-test-' + name + '.pending')] if name else list(state.glob('.kernel-test-*.pending'))
    for path in paths:
        if not path.exists() and not path.is_symlink():
            continue
        require(re.fullmatch(r'\.kernel-test-[a-z][A-Za-z0-9.-]*\.pending', path.name), 'Invalid pending journal name')
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600 and
                info.st_uid == os.geteuid() and info.st_nlink == 1 and info.st_size <= 1024 * 1024,
                'Unsafe pending transaction file')
        path.unlink()
        storage.sync_directory(state)


def publish(state, name, data):
    """Publish complete private bytes while the caller holds the tool lock."""
    state = state_directory(state)
    require(re.fullmatch(r'[a-z][A-Za-z0-9.-]*', name) and isinstance(data, bytes) and
            len(data) <= 1024 * 1024, 'Invalid transaction file')
    target = state / name
    if target.exists() or target.is_symlink():
        raise FileExistsError('Transaction file already exists: ' + name)
    discard_pending(state, name)
    pending = state / ('.kernel-test-' + name + '.pending')
    descriptor = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    # Exclusive kernel-test operation ownership prevents another publication.
    if target.exists() or target.is_symlink():
        raise FileExistsError('Transaction file already exists: ' + name)
    os.replace(pending, target)
    storage.sync_directory(state)
    storage.sync_directory(state.parent)


def save(state, name, value):
    data = (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()
    require(len(data) <= 16384, 'Transaction journal exceeds its bound')
    publish(state, name, data)


def load(state, name):
    descriptor = os.open(state / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600 and
                info.st_uid == os.geteuid() and info.st_nlink == 1 and info.st_size <= 16384,
                'Unsafe transaction journal')
        return json.loads(stream.read(16385))


def checked_sample(sample):
    normal = sample.get('normal_slot')
    storage.pair(normal)
    require(isinstance(sample.get('serial_number'), str) and re.fullmatch('[0-9A-Fa-f]{14}', sample['serial_number']),
            'Missing same-printer identity')
    require(isinstance(sample.get('layout_sha256'), str) and re.fullmatch('[0-9a-f]{64}', sample['layout_sha256']),
            'Missing qualified layout fingerprint')
    hashes = sample.get('payload_sha256')
    require(isinstance(hashes, dict) and set(hashes) == set(storage.PAYLOADS) and
            all(isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) for value in hashes.values()),
            'Missing complete payload inventory')
    return sample


def protected(sample):
    return {key: sample[key] for key in ('normal_slot', 'serial_number', 'layout_sha256')}, {
        name: digest for name, digest in sample['payload_sha256'].items()
        if name not in storage.pair(sample['normal_slot'])}


def guard_context(state, guard, untouched=(), all_payloads=False):
    context = checked_sample(load(state, 'pair-context.json'))
    current = checked_sample(guard())
    require(protected(context) == protected(current), 'Original pair, identity or layout changed; retain backups')
    if all_payloads:
        require(current['payload_sha256'] == context['payload_sha256'], 'Payload changed before staging; retain backups')
    for name in untouched:
        require(current['payload_sha256'][name] == context['payload_sha256'][name],
                'Inactive payload changed before its owned write; retain backups')
    return context


def inventory_hashes():
    """Read all four payloads without loading a rootfs partition into RAM."""
    result = {}
    for name, (_, size) in storage.PAYLOADS.items():
        with os.fdopen(storage.block_open(name), 'rb') as stream:
            result[name] = storage.stream_digest(stream, size)
    return result


def prepare(state, guard):
    """Back up both inactive payloads; publish readiness only after readback."""
    state = state_directory(state)
    require(not (state / 'pair-context.json').exists(), 'Pair transaction already exists; report/recover it first')
    initial = checked_sample(guard())
    normal = initial['normal_slot']
    storage.backup_pair(state / 'pair-backup', normal, initial['serial_number'], initial['layout_sha256'],
                        {name: initial['payload_sha256'][name] for name in storage.pair(normal)})
    current = checked_sample(guard())
    require(initial == current, 'Payload or guarded stock state changed during backup')
    save(state, 'pair-context.json', initial)
    return initial


def source_open(path, size, expected):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(descriptor)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1 and
                stat.S_IMODE(info.st_mode) == 0o600 and info.st_size == size,
                'Unsafe or incorrectly sized payload source')
        with os.fdopen(os.dup(descriptor), 'rb') as stream:
            require(storage.stream_digest(stream, size) == expected, 'Payload source checksum mismatch')
        os.lseek(descriptor, 0, os.SEEK_SET)
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def write_payload(name, normal, source, size, expected):
    """Write only the verified prefix, then read it back through a fresh handle."""
    require(name in storage.pair(normal), 'Refusing an original/default payload write')
    require(type(size) is int and 0 < size <= storage.PAYLOADS[name][1], 'Payload does not fit the inactive slot')
    source_fd = source_open(source, size, expected)
    try:
        target = storage.block_open(name, normal_slot=normal)
        try:
            digest = hashlib.sha256()
            offset = 0
            while offset < size:
                data = os.pread(source_fd, min(storage.CHUNK, size - offset), offset)
                require(bool(data), 'Payload source was truncated during staging')
                digest.update(data)
                done = 0
                while done < len(data):
                    count = os.pwrite(target, data[done:], offset + done)
                    require(count > 0, 'Short inactive payload write')
                    done += count
                offset += len(data)
            os.fsync(target)
            require(digest.hexdigest() == expected and os.fstat(source_fd).st_size == size,
                    'Payload source changed during staging; recover from backups')
        finally:
            os.close(target)
    finally:
        os.close(source_fd)
    with os.fdopen(storage.block_open(name), 'rb') as stream:
        digest = hashlib.sha256()
        remaining = size
        while remaining:
            data = stream.read(min(storage.CHUNK, remaining))
            require(bool(data), 'Truncated inactive payload readback')
            digest.update(data)
            remaining -= len(data)
        require(digest.hexdigest() == expected, 'Inactive payload readback failed; retain backups')


def verified_backups(state, context):
    return storage.verify_pair(state / 'pair-backup', context['normal_slot'],
                               context['serial_number'], context['layout_sha256'])


def stage(state, guard, candidates):
    """Stage a pair with durable intent before the first device write; never boot."""
    state = state_directory(state)
    require(not (state / 'pair-stage-intent.json').exists(), 'Staging already started; restore before another attempt')
    context = guard_context(state, guard, all_payloads=True)
    names = storage.pair(context['normal_slot'])
    require(set(candidates) == set(names), 'Candidate must contain both inactive payloads')
    verified_backups(state, context)
    for name in names:
        candidate = candidates[name]
        size = candidate['size']
        require(type(size) is int and 0 < size <= storage.PAYLOADS[name][1], 'Candidate payload does not fit')
        if name.startswith('boot'):
            require(size == storage.PAYLOADS[name][1], 'Kernel candidate must include the full guarded slot image')
        descriptor = source_open(candidate['path'], size, candidate['sha256'])
        os.close(descriptor)
    guard_context(state, guard, all_payloads=True)
    save(state, 'pair-stage-intent.json', {name: {key: candidates[name][key] for key in ('size', 'sha256')} for name in names})
    for index, name in enumerate(names):
        guard_context(state, guard, untouched=names[index:])
        save(state, 'pair-write-' + name + '.json', {'started': True})
        candidate = candidates[name]
        write_payload(name, context['normal_slot'], candidate['path'], candidate['size'], candidate['sha256'])
    guard_context(state, guard)
    save(state, 'pair-stage-verified.json', {'verified': True})


def restore(state, guard):
    """Restore both complete originals; interrupted restoration is retryable."""
    state = state_directory(state)
    context = guard_context(state, guard)
    receipt = verified_backups(state, context)
    intent = load(state, 'pair-stage-intent.json')
    require(set(intent) == set(storage.pair(context['normal_slot'])) and
            all(isinstance(value, dict) and type(value.get('size')) is int and
                0 < value['size'] <= storage.PAYLOADS[name][1] and
                isinstance(value.get('sha256'), str) and re.fullmatch('[0-9a-f]{64}', value['sha256'])
                for name, value in intent.items()), 'Invalid owned staging intent; retain backups')
    if (state / 'pair-restore-verified.json').exists():
        guard_context(state, guard, all_payloads=True)
        return receipt
    if not (state / 'pair-restore-intent.json').exists():
        save(state, 'pair-restore-intent.json', {'started': True})
    for record in receipt['payloads']:
        guard_context(state, guard)
        write_payload(record['name'], context['normal_slot'], state / 'pair-backup' / (record['name'] + '.backup'),
                      record['size'], record['sha256'])
    guard_context(state, guard, all_payloads=True)
    verified_backups(state, context)
    if not (state / 'pair-restore-verified.json').exists():
        save(state, 'pair-restore-verified.json', {'verified': True})
    # Keep backups: boot environment, normal stock health and final report checks
    # must also pass before the outer kernel-test workflow may clean anything.
    return receipt
