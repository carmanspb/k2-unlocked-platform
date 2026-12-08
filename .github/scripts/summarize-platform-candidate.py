"""Record one exact prepared Platform artifact descriptor for orchestration."""

import json
import os
from pathlib import Path
import re
import subprocess

manifest = json.loads((Path(os.environ['RELEASE_ASSETS']) / 'distribution-assets.json').read_text())
source = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
checksum = os.environ['ARTIFACT_DIGEST'].removeprefix('sha256:')
if manifest['source_revision'] != source or not re.fullmatch('[0-9a-f]{64}', checksum):
    raise ValueError('Prepared Platform artifact identity differs from the selected checkout')
record = {'repository': os.environ['GITHUB_REPOSITORY'], 'source_commit': source,
          'workflow_commit': os.environ['GITHUB_SHA'], 'branch': os.environ['GITHUB_REF_NAME'],
          'workflow': '.github/workflows/prepare-release.yml', 'run_id': int(os.environ['GITHUB_RUN_ID']),
          'artifact_id': int(os.environ['ARTIFACT_ID']), 'sha256': checksum}
with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as output:
    output.write(f"Prepared Platform {manifest['platform_version']}\n")
    output.write('Release required: ' + str(manifest.get('release_required', True)).lower() + '\n')
    output.write('```json\n' + json.dumps(record, sort_keys=True) + '\n```\n')
