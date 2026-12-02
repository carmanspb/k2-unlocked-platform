"""Coordinate a shared-image trial using the guarded paired storage transaction."""
import pair_transaction as transaction


def start(state, guard, candidates, model, arm):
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

    transaction.prepare(state, guard)
    transaction.stage(state, guard, candidates)
    transaction.guard_context(state, guard)
    request = {'slot': slot, 'mode': route}
    transaction.save(state, 'shared-trial-request.json', request)
    arm(slot, route)


def restore(state, guard, reconcile):
    """Reconcile the owned boot request before restoring verified backups."""
    path = state / 'shared-trial-request.json'
    if path.exists():
        request = transaction.load(state, path.name)
        if (not isinstance(request, dict) or set(request) != {'slot', 'mode'} or
                request['slot'] not in ('A', 'B') or
                request['mode'] not in ('compatibility-k2-plus', 'compatibility-k2-pro')):
            raise ValueError('Invalid compatibility boot request')
        current = transaction.guard_context(state, guard)
        if request['slot'] == current['normal_slot']:
            raise ValueError('Compatibility boot request names the normal slot')
        reconcile(request['slot'], request['mode'])
    return transaction.restore(state, guard)
