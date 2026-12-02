"""Coordinate a shared-image trial using the guarded paired storage transaction."""
import os
import re
import stat

import pair_storage as storage
import pair_transaction as transaction


def start(state, guard, candidates, model, kernel_release, arm):
    """Back up and verify both writes before allowing the one-time boot request."""
    if model not in ('k2-plus', 'k2-pro'):
        raise ValueError('Unsupported compatibility model')
    route = 'compatibility-' + model
    original = guard()
    normal_slot = original['normal_slot']
    if normal_slot not in ('A', 'B'):
        raise ValueError('Unknown normal slot')
    slot = 'B' if normal_slot == 'A' else 'A'
    if set(candidates) != {'boot' + slot, 'rootfs' + slot}:
        raise ValueError('Compatibility payloads must target the inactive pair')

    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-k2unlocked-[0-9]+\.[0-9]+\.[0-9]+', kernel_release):
        raise ValueError('Invalid shared kernel release')
    transaction.prepare(state, guard)
    transaction.stage(state, guard, candidates)
    transaction.guard_context(state, guard)
    request = {'slot': slot, 'mode': route, 'kernel_release': kernel_release}
    transaction.save(state, 'shared-trial-request.json', request)
    arm(slot, route)


def restore(state, guard, reconcile):
    """Reconcile the owned boot request before restoring verified backups."""
    path = state / 'shared-trial-request.json'
    if path.exists():
        request = transaction.load(state, path.name)
        if (not isinstance(request, dict) or set(request) != {'slot', 'mode', 'kernel_release'} or
                request['slot'] not in ('A', 'B') or
                request['mode'] not in ('compatibility-k2-plus', 'compatibility-k2-pro')):
            raise ValueError('Invalid compatibility boot request')
        current = transaction.guard_context(state, guard)
        if request['slot'] == current['normal_slot']:
            raise ValueError('Compatibility boot request names the normal slot')
        reconcile(request['slot'], request['mode'])
    return transaction.restore(state, guard)


def assess(request, log, *, stock_restored):
    """Classify bounded trial output after stock restoration has been verified."""
    if stock_restored is not True:
        raise ValueError('Stock restoration must verify before reporting a trial result')
    if request['slot'] not in ('A', 'B') or request['mode'] not in (
            'compatibility-k2-plus', 'compatibility-k2-pro'):
        raise ValueError('Invalid shared trial request')
    if not isinstance(log, bytes) or len(log) > 132 * 1024:
        raise ValueError('Shared trial log exceeds its bound')
    if not log:
        return {'status': 'inconclusive', 'reason': 'missing-trial-evidence'}
    lines = log.decode('utf-8', errors='replace').splitlines()
    expected_model = request['mode'].removeprefix('compatibility-')
    expected_root = '/dev/mmcblk0p' + {'A': '6', 'B': '7'}[request['slot']]
    build = request['kernel_release']
    expected = {'model': expected_model, 'kernel': build, 'root': expected_root}
    if any('The selected device tree disagrees with the stock model.' == line or
           any(marker in line for marker in ('Kernel panic', 'Oops:', 'BUG:', 'WARNING: CPU:'))
           for line in lines):
        return {'status': 'failed', 'reason': 'trial-fault-observed'}
    for field, value in expected.items():
        observed = [line.partition('=')[2] for line in lines if line.startswith(field + '=')]
        if observed and observed != [value]:
            return {'status': 'failed', 'reason': 'trial-identity-mismatch'}
        if not observed:
            return {'status': 'inconclusive', 'reason': 'incomplete-trial-evidence'}
    if not {'K2 compatibility check booted', 'Compatibility startup checks completed.'} <= set(lines):
        return {'status': 'inconclusive', 'reason': 'incomplete-trial-evidence'}
    return {'status': 'passed', 'reason': 'shared-kernel-startup-confirmed'}


def read_evidence(state):
    """Read the bounded private log written by the trial rootfs."""
    state = transaction.state_directory(state)
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        descriptor = os.open(state / 'shared-trial.log', flags)
    except FileNotFoundError:
        return b''
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
                info.st_nlink != 1 or info.st_mode & 0o077 or info.st_size > 132 * 1024):
            raise ValueError('Unsafe shared trial log')
        log = stream.read(132 * 1024 + 1)
        if len(log) != info.st_size:
            raise ValueError('Shared trial log changed during retrieval')
        return log


def report(state, guard, reconcile, verify_stock, *, manual_recovery=False):
    """Restore owned state and publish the result while the command holds its lock."""
    state = transaction.state_directory(state)
    name = 'shared-trial-result.json'
    try:
        saved = transaction.load(state, name)
    except FileNotFoundError:
        saved = None
    if (state / 'pair-stage-intent.json').exists():
        if saved is None:
            restore(state, guard, reconcile)
        else:
            transaction.guard_context(state, guard, all_payloads=True)
    if verify_stock() is not True:
        raise ValueError('Stock verification failed; recovery state has been retained')
    if saved is not None:
        return saved

    try:
        request = transaction.load(state, 'shared-trial-request.json')
    except FileNotFoundError:
        result = {'status': 'inconclusive', 'reason': 'trial-not-requested'}
    else:
        try:
            log = read_evidence(state)
        except (OSError, ValueError):
            result = {'status': 'inconclusive', 'reason': 'unsafe-trial-evidence'}
        else:
            result = assess(request, log, stock_restored=True)
    result.update(stock_restored=True, manual_recovery=bool(manual_recovery))
    transaction.save(state, name, result)
    return result


def discard_restored_backups(state, guard):
    """Remove only owned backup files after the durable verified report."""
    state = transaction.state_directory(state)
    if not (state / 'pair-stage-intent.json').is_file():
        return
    result = transaction.load(state, 'shared-trial-result.json')
    if result.get('stock_restored') is not True or not (state / 'pair-restore-verified.json').is_file():
        raise ValueError('Verified restoration and report required before deleting backups')
    context = transaction.guard_context(state, guard, all_payloads=True)
    backup = state / 'pair-backup'
    if not backup.exists() and not backup.is_symlink():
        return
    backup = transaction.state_directory(backup)
    inactive = 'B' if context['normal_slot'] == 'A' else 'A'
    allowed = {'boot' + inactive + '.backup', 'rootfs' + inactive + '.backup', 'verified.json'}
    files = list(backup.iterdir())
    for path in files:
        info = path.lstat()
        if (path.name not in allowed or not stat.S_ISREG(info.st_mode) or
                info.st_uid != os.geteuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError('Unknown or unsafe shared trial backup file')
    for path in files:
        path.unlink()
    backup.rmdir()
    storage.sync_directory(state)
