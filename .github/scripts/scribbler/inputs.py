"""Apply the shared kernel audit path policy to every PR's complete diff."""
import argparse
import fnmatch
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / '.github/workflows/kernel-audit.yml'


def patterns(workflow=WORKFLOW):
    # One source of truth: the push event uses these same path patterns.
    # The PR gate evaluates the entire git diff, including deleted and moved paths.
    on = workflow.read_text().split('permissions:', 1)[0]
    result = re.findall(r"^      - '([^']+)'$", on, re.M)
    if not result or not any(not p.startswith('!') for p in result):
        raise ValueError('missing kernel audit path policy')
    return result


def required(paths, policy):
    for path in paths:
        selected = False
        for pattern in policy:
            if fnmatch.fnmatchcase(path, pattern.lstrip('!')):
                selected = not pattern.startswith('!')
        if selected:
            return True
    return False


def gate(host, inputs, needed, audit):
    return (host == 'success' and inputs == 'success' and
            ((needed == 'true' and audit == 'success') or
             (needed == 'false' and audit == 'skipped')))


def changed(args):
    if args.event == 'workflow_dispatch':
        return True
    if (args.event != 'pull_request' or not re.fullmatch('[a-f0-9]{40}', args.base)
            or not re.fullmatch('[a-f0-9]{40}', args.head)):
        raise ValueError('missing verified PR commits for kernel audit selection')
    paths = subprocess.check_output(['git', 'diff', '--name-only', '--no-renames',
                                     '-z', args.base + '...' + args.head, '--'], cwd=ROOT)
    return required((os.fsdecode(p) for p in paths.split(b'\0') if p), patterns())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    select = modes.add_parser('changed')
    select.add_argument('--event', required=True)
    select.add_argument('--base', required=True)
    select.add_argument('--head', required=True)
    verify = modes.add_parser('gate')
    for scope in ('host', 'inputs', 'required', 'audit'):
        verify.add_argument('--' + scope, required=True)
    args = parser.parse_args()
    if args.mode == 'changed':
        print('required=' + str(changed(args)).lower())
        return 0
    if not gate(args.host, args.inputs, args.required, args.audit):
        print('Required verification failed: host=%s input-policy=%s kernel-required=%s kernel-audit=%s'
              % (args.host, args.inputs, args.required, args.audit))
        return 1
    print('Required verification passed; kernel audit ' + args.audit)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
