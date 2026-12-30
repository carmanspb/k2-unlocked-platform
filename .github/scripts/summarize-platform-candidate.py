"""Record one exact prepared Platform artifact descriptor for orchestration."""

import json
import os
from pathlib import Path
import re
import subprocess

manifest = json.loads((Path(os.environ['RELEASE_ASSETS']) / 'distribution-assets.json').read_text())
source = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
receipt = json.loads((Path(os.environ['RELEASE_ASSETS']) / 'release-source.json').read_text())
checksum = os.environ['ARTIFACT_DIGEST'].removeprefix('sha256:')
if (manifest['source_revision'] != receipt['source_commit'] or source != receipt['selected_source_commit']
        or receipt['workflow_commit'] != os.environ['GITHUB_SHA'] or receipt['workflow_ref'] != 'main'
        or receipt['repository'] != os.environ['GITHUB_REPOSITORY']
        or receipt['run_id'] != int(os.environ['GITHUB_RUN_ID'])
        or os.environ['GITHUB_REF_NAME'] != 'main' or not re.fullmatch('[0-9a-f]{64}', checksum)):
    raise ValueError('Prepared Platform artifact identity differs from the selected checkout')
record = {key: value for key, value in receipt.items() if key != 'schema_version'}
record.update({'branch': 'main',
          'workflow': '.github/workflows/prepare-release.yml', 'run_id': int(os.environ['GITHUB_RUN_ID']),
          'artifact_id': int(os.environ['ARTIFACT_ID']), 'sha256': checksum})
with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as output:
    output.write(f"Prepared Platform {manifest['platform_version']}\n")
    output.write('Release required: ' + str(manifest.get('release_required', True)).lower() + '\n')
    output.write('```json\n' + json.dumps(record, sort_keys=True) + '\n```\n')
