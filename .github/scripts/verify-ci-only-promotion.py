"""Prove that a main CI-only PR promotes exact verified develop tooling."""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
REPO = 'carmanspb/k2-unlocked-platform'
CONTEXT = 'platform/develop-build-verified'
SHA = r'[a-f0-9]{40}'
HASH = r'[a-f0-9]{64}'


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)


def api(endpoint):
    return json.loads(subprocess.check_output(['gh', 'api', f'repos/{REPO}/{endpoint}']))


def prove_parity(base, head, merge, develop):
    require(all(re.fullmatch(SHA, x) for x in (base, head, merge, develop)), 'Expected exact source SHAs')
    require(git('show', '-s', '--format=%P', merge).decode().split() == [base, head], 'Expected exact PR merge')
    paths = git('diff', '--name-only', '--no-renames', '-z', base, merge).split(b'\0')[:-1]
    require(paths, 'No CI-only paths changed')
    require(git('diff', '--name-only', '--no-renames', '-z', base+'...'+head).split(b'\0')[:-1] == paths,
            'Merge adds paths beyond the approved PR')
    for raw in paths:
        path = os.fsdecode(raw)
        require(git('ls-tree', merge, '--', path) == git('ls-tree', develop, '--', path),
                f'CI-only change is not identical to verified develop: {path}')
    return [os.fsdecode(path) for path in paths]


def develop_artifact(sha):
    statuses = api(f'commits/{sha}/status')['statuses']
    rows = [r for r in statuses if r['context'] == CONTEXT]
    require(len(rows) == 1 and rows[0]['state'] == 'success', 'Exact develop build has not succeeded')
    url = rows[0]['target_url']
    match = re.fullmatch(f'https://github.com/{REPO}/actions/runs/([0-9]+)', url)
    require(match, 'Develop status has no exact build run')
    run_id = match[1]
    run = api(f'actions/runs/{run_id}')
    require(run['path'] == '.github/workflows/develop-build.yml' and run['head_sha'] == sha
            and run['head_branch'] == 'develop' and run['status'] == 'completed'
            and run['conclusion'] == 'success', 'Required status does not identify a successful exact develop build')
    artifacts = api(f'actions/runs/{run_id}/artifacts?name=confirmed-hardware-qualification&per_page=100')['artifacts']
    artifacts = [a for a in artifacts if a['name'] == 'confirmed-hardware-qualification']
    require(len(artifacts) == 1, 'Require one actual confirmed hardware receipt artifact')
    art = artifacts[0]
    require(not art['expired'] and art['workflow_run']['id'] == int(run_id)
            and art['workflow_run']['head_sha'] == sha and re.fullmatch('sha256:'+HASH, art['digest']),
            'Confirmed artifact does not belong to the exact develop run')
    return url, art


def verify_receipt(art):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'hardware.zip'
        with path.open('wb') as output:
            subprocess.run(['gh', 'api', f"repos/{REPO}/actions/artifacts/{art['id']}/zip"], stdout=output, check=True)
        with path.open('rb') as stream:
            require('sha256:'+hashlib.file_digest(stream, 'sha256').hexdigest() == art['digest'], 'Hardware artifact digest differs')
        with zipfile.ZipFile(path) as bundle:
            matches = [i for i in bundle.infolist() if PurePosixPath(i.filename).name == 'confirmed-receipt.json']
            require(len(matches) == 1 and 0 < matches[0].file_size < 1024*1024, 'Missing exact hardware receipt')
            data = bundle.read(matches[0])
        result = json.loads(data)
    identity = {name: result[name] for name in ('image_sha256', 'diagnostic_rootfs_sha256', 'scribbler_revision')}
    require(re.fullmatch(HASH, identity['image_sha256']) and re.fullmatch(HASH, identity['diagnostic_rootfs_sha256'])
            and re.fullmatch(SHA, identity['scribbler_revision']), 'Invalid actual hardware artifact identity')
    gate = runpy.run_path(str(ROOT / '.github/scripts/scribbler/confirmed.py'))
    gate['validate_receipt'](result, identity)
    return dict(identity, confirmed_receipt_sha256=hashlib.sha256(data).hexdigest())


def main():
    require(os.environ['GITHUB_REPOSITORY'] == REPO, 'Unexpected repository')
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())['pull_request']
    base, head, merge = event['base']['sha'], event['head']['sha'], os.environ['GITHUB_SHA']
    git('fetch', '--no-tags', 'origin', 'develop')
    develop = git('rev-parse', 'FETCH_HEAD').decode().strip()
    paths = prove_parity(base, head, merge, develop)
    url, artifact = develop_artifact(develop)
    identity = verify_receipt(artifact)
    record = dict(identity, main_base=base, ci_only_head=head, main_merge=merge, develop=develop,
                  exact_ci_paths=paths, develop_run=url, hardware_artifact_id=artifact['id'],
                  hardware_artifact_digest=artifact['digest'], qualification='develop artifact; not old main kernel')
    Path('work/ci-only-receipt.json').parent.mkdir(parents=True, exist_ok=True)
    Path('work/ci-only-receipt.json').write_text(json.dumps(record, sort_keys=True, indent=2)+'\n')
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as summary:
        summary.write('Verified exact develop hardware artifact, not the old main kernel.\n\n```json\n'+json.dumps(record, indent=2)+'\n```\n')


if __name__ == '__main__':
    main()
