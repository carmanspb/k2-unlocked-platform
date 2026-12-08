"""Reject promotion merges that would change the verified develop source tree."""

import json
import os
from pathlib import Path
import re
import subprocess


def github_commit(repository, revision):
    return json.loads(subprocess.check_output(
        ['gh', 'api', f'repos/{repository}/git/commits/{revision}'], text=True))


def verify(event, repository, merge_sha, request=github_commit):
    pull = event['pull_request']
    head, base = pull['head'], pull['base']
    if (base['ref'] != 'main' or head['ref'] != 'develop'
            or (head.get('repo') or {}).get('full_name') != repository):
        raise ValueError('Promote develop from this repository into main')
    for sha in (merge_sha, head['sha'], base['sha']):
        if not re.fullmatch('[0-9a-f]{40}', sha):
            raise ValueError('Expected an exact promotion commit SHA')
    merge = request(repository, merge_sha)
    if [parent['sha'] for parent in merge['parents']] != [base['sha'], head['sha']]:
        raise ValueError('Expected the two-parent merge for this exact promotion PR')
    source = request(repository, head['sha'])
    if merge['tree']['sha'] != source['tree']['sha']:
        raise ValueError('Promotion must preserve the complete verified develop tree')


if __name__ == '__main__':
    verify(json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text()),
           os.environ['GITHUB_REPOSITORY'], os.environ['GITHUB_SHA'])
