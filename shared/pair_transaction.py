# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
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


def guard_recovery_layout(state, check_layout):
    context = checked_sample(load(state, 'pair-context.json'))
    expected, _ = protected(context)
    require(check_layout() == expected, 'Original slot, identity or layout changed; retain backups')
    return context


def guard_context(state, guard, untouched=(), all_payloads=False, *, staged_baseline=None):
    context = checked_sample(load(state, 'pair-context.json'))
    current = checked_sample(guard())
    require(protected(context) == protected(current), 'Original pair, identity or layout changed; retain backups')
    reference = context if staged_baseline is None else staged_baseline
    if all_payloads:
        require(current['payload_sha256'] == reference['payload_sha256'], 'Payload changed before staging; retain backups')
    for name in untouched:
        require(current['payload_sha256'][name] == reference['payload_sha256'][name],
                'Inactive payload changed before its owned write; retain backups')
    return context


def inventory_hashes(*, progress=None, names=None):
    """Read the requested partitions. Full inventory remains the default."""
    names = tuple(storage.PAYLOADS if names is None else names)
    require(names and len(set(names)) == len(names) and set(names) <= storage.PAYLOADS.keys(),
            'Invalid partition selection')
    result = {}
    total = sum(storage.PAYLOADS[name][1] for name in names)
    offset = 0
    meter = storage.byte_progress('Calculating slot checksums', progress) if progress else None

    def advance(done, _size):
        meter(offset + done, total)

    if meter:
        meter(0, total)
    for name in names:
        size = storage.PAYLOADS[name][1]
        with os.fdopen(storage.block_open(name), 'rb') as stream:
            result[name] = storage.stream_digest(stream, size, advance=advance if meter else None)
        offset += size
    return result


def prepare(state, guard, *, initial=None, progress=None, immediate_stage=False):
    """Back up both inactive payloads; publish readiness only after readback."""
    state = state_directory(state)
    require(not (state / 'pair-context.json').exists(), 'Pair transaction already exists; report/recover it first')
    if initial is None:
        if progress:
            progress('Checking the current slot contents before backup…')
        initial = guard()
    initial = checked_sample(initial)
    normal = initial['normal_slot']
    storage.backup_pair(state / 'pair-backup', normal, initial['serial_number'], initial['layout_sha256'],
                        {name: initial['payload_sha256'][name] for name in storage.pair(normal)}, progress=progress)
    # In the combined compatibility flow stage() checks all four partitions
    # against this context after verifying the backups and before write intent.
    # Standalone preparation must verify the slots before returning to its caller.
    if not immediate_stage:
        if progress:
            progress('Backups verified. Checking that both slots stayed unchanged during backup…')
        require(initial == checked_sample(guard()), 'Payload or guarded stock state changed during backup')
    save(state, 'pair-context.json', initial)
    return initial


def source_open(path, size, expected, *, progress=None):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(descriptor)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1 and
                stat.S_IMODE(info.st_mode) == 0o600 and info.st_size == size,
                'Unsafe or incorrectly sized payload source')
        with os.fdopen(os.dup(descriptor), 'rb') as stream:
            require(storage.stream_digest(stream, size, advance=progress) == expected, 'Payload source checksum mismatch')
        os.lseek(descriptor, 0, os.SEEK_SET)
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def write_and_sync(target, source_fd, size, expected, progress, write_progress, sync_progress=None):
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
        if write_progress:
            write_progress(offset, size)
    if progress:
        progress('      Saving the write to storage before readback…')
    if sync_progress:
        sync_progress()
    os.fsync(target)
    require(digest.hexdigest() == expected and os.fstat(source_fd).st_size == size,
            'Payload source changed during staging; recover from backups')


def observe_transfer(observer, phase, done, total):
    if observer:
        try:
            observer(phase, done, total)
        except Exception:
            # Observing a transfer is optional and cannot affect its checks.
            pass


def transfer_progress(phase, observer, existing):
    if not observer:
        return existing

    def advance(done, total):
        if existing:
            existing(done, total)
        observe_transfer(observer, phase, done, total)
    return advance


def write_payload(name, normal, source, size, expected, *, progress=None, observe=None):
    """Write only the verified prefix, then read it back through a fresh handle."""
    require(name in storage.pair(normal), 'Refusing an original/default payload write')
    require(type(size) is int and 0 < size <= storage.PAYLOADS[name][1], 'Payload does not fit the inactive slot')
    observe_transfer(observe, 'source', 0, size)
    if progress:
        progress('      Verifying the source file checksum before writing…')
    checksum = storage.byte_progress('Source checksum', progress) if progress else None
    if checksum:
        checksum(0, size)
    source_fd = source_open(source, size, expected, progress=checksum)
    write_progress = transfer_progress('write', observe, storage.byte_progress('Write', progress) if progress else None)
    read_progress = transfer_progress('readback', observe, storage.byte_progress('Readback', progress) if progress else None)
    try:
        if write_progress:
            write_progress(0, size)
        target = storage.block_open(name, normal_slot=normal)
        try:
            write_and_sync(target, source_fd, size, expected, progress, write_progress,
                           (lambda: observe_transfer(observe, 'sync', 0, size)) if observe else None)
        finally:
            os.close(target)
    finally:
        os.close(source_fd)
    if read_progress:
        read_progress(0, size)
    with os.fdopen(storage.block_open(name), 'rb') as stream:
        digest = hashlib.sha256()
        remaining = size
        while remaining:
            data = stream.read(min(storage.CHUNK, remaining))
            require(bool(data), 'Truncated inactive payload readback')
            digest.update(data)
            remaining -= len(data)
            if read_progress:
                read_progress(size - remaining, size)
        require(digest.hexdigest() == expected, 'Inactive payload readback failed; retain backups')
    if progress:
        progress('      Readback verified.')


def verified_backups(state, context, *, progress=None):
    return storage.verify_pair(state / 'pair-backup', context['normal_slot'],
                               context['serial_number'], context['layout_sha256'], progress=progress)


def verify_candidate_files(names, candidates):
    for name in names:
        candidate = candidates[name]
        size = candidate['size']
        require(type(size) is int and 0 < size <= storage.PAYLOADS[name][1], 'Candidate payload does not fit')
        if name.startswith('boot'):
            require(size == storage.PAYLOADS[name][1], 'Kernel candidate must include the full guarded slot image')
        descriptor = source_open(candidate['path'], size, candidate['sha256'])
        os.close(descriptor)


def verify_staging_boundary(state, guard, selected_guard, untouched, staged_baseline):
    """The active pair stays protected throughout. A written target has its own readback."""
    if selected_guard is None:
        guard_context(state, guard, untouched=untouched, staged_baseline=staged_baseline)
        return
    context = checked_sample(load(state, 'pair-context.json'))
    identity, expected = protected(context)
    reference = context if staged_baseline is None else checked_sample(staged_baseline)
    for name in untouched:
        expected[name] = reference['payload_sha256'][name]
    current = selected_guard(names=tuple(expected))
    require(current == dict(identity, payload_sha256=expected),
            'Protected or untouched payload, identity or layout changed; retain backups')


def stage(state, guard, candidates, *, progress=None, staged_baseline=None, selected_guard=None):
    """Stage a pair with durable intent before the first device write; never boot."""
    state = state_directory(state)
    intent_path = state / 'pair-stage-intent.json'
    require(intent_path.exists() == (staged_baseline is not None),
            'Unexpected staging state; restore before another attempt')
    if progress:
        progress('Checking backup checksums and test files before staging…')
    # The saved context identifies the backups. Check the live slots once
    # these file checks finish, before recording intent to write.
    context = checked_sample(load(state, 'pair-context.json'))
    names = storage.pair(context['normal_slot'])
    require(set(candidates) == set(names), 'Candidate must contain both inactive payloads')
    verified_backups(state, context, progress=progress)
    verify_candidate_files(names, candidates)
    if progress:
        progress('Checking that both slots still match the backup inventory before staging…')
    guard_context(state, guard, all_payloads=True, staged_baseline=staged_baseline)
    intent = {name: {key: candidates[name][key] for key in ('size', 'sha256')} for name in names}
    if staged_baseline is None:
        save(state, intent_path.name, intent)
    else:
        # Keep the old recovery intent until the next one is durable.
        next_intent = state / 'pair-next-stage-intent.json'
        save(state, next_intent.name, intent)
        next_intent.replace(intent_path)
        storage.sync_directory(state)
    for index, name in enumerate(names):
        kind = 'kernel' if name.startswith('boot') else 'root filesystem'
        # The full comparison above covers the first write. Recheck after it
        # before touching the second payload, which must still be unchanged.
        if index:
            if progress:
                progress(f'Verifying the original slot and untouched {kind} before the next write…')
            verify_staging_boundary(state, guard, selected_guard, names[index:], staged_baseline)
        if progress:
            progress(f'Staging the test {kind}…')
        save(state, 'pair-write-' + name + '.json', {'started': True})
        candidate = candidates[name]
        write_payload(name, context['normal_slot'], candidate['path'], candidate['size'], candidate['sha256'],
                      progress=progress)
    if progress:
        progress('Both test files passed readback. Verifying that the original slot is unchanged…')
    verify_staging_boundary(state, guard, selected_guard, (), staged_baseline)
    save(state, 'pair-stage-verified.json', {'verified': True})


def restore(state, guard, *, progress=None, check_layout=None):
    """Restore both complete originals; interrupted restoration is retryable."""
    state = state_directory(state)
    if progress:
        progress('Checking slot contents and validating the backup before restoration…')
    context = (guard_recovery_layout(state, check_layout) if check_layout
               else guard_context(state, guard))
    receipt = verified_backups(state, context, progress=progress)
    require(all(record['sha256'] == context['payload_sha256'][record['name']] for record in receipt['payloads']),
            'Recovery backup does not match the pre-test inventory; retain backups')
    intent = load(state, 'pair-stage-intent.json')
    require(set(intent) == set(storage.pair(context['normal_slot'])) and
            all(isinstance(value, dict) and type(value.get('size')) is int and
                0 < value['size'] <= storage.PAYLOADS[name][1] and
                isinstance(value.get('sha256'), str) and re.fullmatch('[0-9a-f]{64}', value['sha256'])
                for name, value in intent.items()), 'Invalid owned staging intent; retain backups')
    if (state / 'pair-restore-verified.json').exists():
        if progress:
            progress('Comparing the previously restored slots with the original checksums…')
        guard_context(state, guard, all_payloads=True)
        return receipt
    if not (state / 'pair-restore-intent.json').exists():
        save(state, 'pair-restore-intent.json', {'started': True})
    for record in receipt['payloads']:
        if progress:
            kind = 'kernel' if record['name'].startswith('boot') else 'root filesystem'
            progress(f"Restoring and verifying the previous {kind} in the test slot…")
        if check_layout:
            guard_recovery_layout(state, check_layout)
        else:
            guard_context(state, guard)
        write_payload(record['name'], context['normal_slot'], state / 'pair-backup' / (record['name'] + '.backup'),
                      record['size'], record['sha256'], progress=progress)
    if progress:
        progress('Verifying both slots against their pre-test checksums…')
    guard_context(state, guard, all_payloads=True)
    if not (state / 'pair-restore-verified.json').exists():
        save(state, 'pair-restore-verified.json', {'verified': True})
    # Keep backups: boot environment, normal stock health and final report checks
    # must also pass before the outer kernel-test workflow may clean anything.
    return receipt
