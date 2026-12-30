# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Publish the exact Platform archive exercised by the promoted firmware assembly."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import urlencode
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'shared'), str(ROOT / 'feed-tools/scripts')]
from build_identity import checked_version
import candidate_sources as candidates
import assembly_gate as gate

PLATFORM = 'carmanspb/k2-unlocked-platform'
DISTRIBUTION = 'carmanspb/k2-unlocked'
PREPARE = '.github/workflows/prepare-release.yml'
ASSEMBLE = '.github/workflows/assemble-candidate.yml'
ROLES = {'platform': 'rootfs.tar', 'kernel': 'kernel-bundle.tar', 'platform-tools': 'platform-tools.tar'}
COMPAT = ('kernel-test.py', 'kernel-test.zip', 'kernel-test.zip.sha256')
MANIFEST = 'distribution-assets.json'
WORK = ROOT / 'work/publication'


def check_selection(selection, source, version):
    selected = selection.get('platform', {})
    channel = version.split('-', 1)[1].split('.')[0] if '-' in version else 'stable'
    if (selection.get('schema_version') != 1 or selection.get('channel') != channel or
            selected.get('source') != source or selected.get('version') != version):
        raise ValueError('Firmware candidate selection differs from the approved Platform artifact')


def check_assembly(assembly, platform, manifest):
    if assembly.get('schema') != 2:
        raise ValueError('Expected schema 2 assembly inputs')
    for role, filename in ROLES.items():
        required = {'repository': PLATFORM, 'branch': platform['branch'], 'revision': platform['source_commit'],
                    'filename': filename, 'sha256': manifest['files'][filename]}
        if any(assembly['artifacts'][role].get(key) != value for key, value in required.items()):
            raise ValueError(f'Assembly inputs differ for {role}')


def unpack_platform(archive, source, output):
    with zipfile.ZipFile(archive) as bundle:
        files = candidates.members(bundle)
        manifest = candidates.read_json(bundle, files, MANIFEST)
        if manifest['schema'] != 1 or manifest['source_revision'] != source['source_commit']:
            raise ValueError('Platform release manifest differs from source')
        version = checked_version(manifest['platform_version'])
        if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:-(?:alpha|beta)\.[1-9][0-9]*)?', version):
            raise ValueError('Only stable, alpha and beta releases are supported')
        branch = 'develop' if '-' in version else 'main'
        if candidates.selected_branch(source) != branch:
            raise ValueError(f'Platform {version} must originate on {branch}')
        expected = set(ROLES.values()) | set(COMPAT) | {MANIFEST}
        if 'layers' in manifest:
            expected.add('diagnostic-userspace.tar.gz')
        candidates.check_archive_source(source, bundle, files)
        if candidates.explicit_source(source):
            expected.add(candidates.SOURCE_RECEIPT)
        if set(files) != expected:
            raise ValueError('Unexpected or incomplete Platform asset set')
        output.mkdir()
        for name, info in files.items():
            if name == candidates.SOURCE_RECEIPT:
                continue
            with bundle.open(info) as incoming, (output / name).open('xb') as target:
                shutil.copyfileobj(incoming, target)
    checksums = {p.name: candidates.digest(p) for p in output.iterdir()}
    compatibility = manifest['compatibility_check']['files']
    for name in COMPAT:
        if checksums[name] != compatibility[f'compatibility-check/artifacts/compatibility-bundle/{name}']:
            raise ValueError(f'Compatibility Check digest differs for {name}')
    if any(checksums[name] != manifest['files'][name] for name in ROLES.values()):
        raise ValueError('Platform distribution archive checksum differs')
    return version, manifest, checksums


def prepare(source, run_id):
    if source['workflow'] != PREPARE:
        raise ValueError('Platform candidate requires the preparation workflow')
    WORK.mkdir(parents=True)
    path = candidates.download_candidate(source, {'repository': PLATFORM}, WORK / 'platform.zip')
    artifact = candidates.github_json(PLATFORM, f"actions/artifacts/{source['artifact_id']}")
    if artifact['name'] != 'platform-release-assets':
        raise ValueError('Incorrect Platform artifact name')
    version, manifest, checksums = unpack_platform(path, source, WORK / 'assets')
    selection, assembly, _ = gate.verify_assembly(
        run_id, WORK / 'assembly', os.environ.get('PROMOTION_SHA') or None,
        os.environ.get('ASSEMBLY_ARTIFACT_ID') or None, os.environ.get('ASSEMBLY_RUN_ATTEMPT') or None)
    check_selection(selection, source, version)
    check_assembly(assembly, source, manifest)
    required = manifest.get('release_required', True)
    if type(required) is not bool:
        raise ValueError('Platform release_required must be a boolean')
    return version, checksums, required


def release_record(tag):
    pages = json.loads(subprocess.check_output(['gh', 'api', '--paginate', '--slurp',
                                              f'repos/{PLATFORM}/releases?per_page=100']))
    records = [item for page in pages for item in page if item['tag_name'] == tag]
    if len(records) > 1:
        raise ValueError('Multiple releases use the selected tag')
    return records[0] if records else None


def ensure_tag(tag, revision):
    existing = subprocess.run(['git', 'rev-parse', '--verify', '--quiet', f'refs/tags/{tag}^{{commit}}'],
                              cwd=ROOT, text=True, capture_output=True)
    if existing.returncode == 0:
        if existing.stdout.strip() != revision:
            raise ValueError('The selected Platform tag points at a different source commit')
    elif existing.returncode == 1:
        subprocess.run(['gh', 'api', '--method', 'POST', f'repos/{PLATFORM}/git/refs',
                        '-f', f'ref=refs/tags/{tag}', '-f', f'sha={revision}', '--silent'], check=True)
    else:
        existing.check_returncode()


def record_component_tags(version, source):
    """Record stable component baselines only after verified publication."""
    if '-' in version:
        return
    manifest = json.loads((WORK / 'assets' / MANIFEST).read_text())
    revision = source['source_commit']
    component_version = checked_version(manifest['kernel_version'])
    if '-' in component_version:
        raise ValueError('Component baselines must be stable versions')
    tag = 'kernel-v' + component_version
    existing = subprocess.run(['git', 'rev-parse', '--verify', '--quiet', f'refs/tags/{tag}^{{commit}}'],
                              cwd=ROOT, capture_output=True, text=True)
    if existing.returncode == 0:
        subprocess.run(['git', 'merge-base', '--is-ancestor', existing.stdout.strip(), revision],
                       cwd=ROOT, check=True)
    elif existing.returncode == 1:
        ensure_tag(tag, revision)
    else:
        existing.check_returncode()


def verify_uploaded_release(release_id, tag, checksums):
    endpoint = f'repos/{PLATFORM}/releases/{release_id}'
    expected = {name: 'sha256:' + digest for name, digest in checksums.items()}
    for _ in range(12):
        result = subprocess.run(['gh', 'api', endpoint], capture_output=True, text=True)
        if result.returncode == 0:
            release = json.loads(result.stdout)
            remote = {a['name']: a['digest'] for a in release['assets']}
            if release['tag_name'] != tag or any(expected.get(name) != sha for name, sha in remote.items()):
                raise ValueError('Uploaded release assets differ from the approved candidate')
            if remote == expected:
                return
        elif '(HTTP 404)' not in result.stderr:
            result.check_returncode()
        time.sleep(5)
    raise ValueError('Complete Platform release assets did not become visible')


def upload_missing(tag, record, checksums):
    remote = {a['name']: a.get('digest') for a in record['assets']}
    if any(name not in checksums or sha != 'sha256:' + checksums[name] for name, sha in remote.items()):
        raise ValueError('Existing release assets differ from the approved candidate')
    missing = sorted(checksums.keys() - remote.keys())
    if not missing:
        return
    if not record['draft']:
        raise ValueError('Published release lacks approved candidate assets')
    release_id = record['id']
    for name in missing:
        endpoint = f'https://uploads.github.com/repos/{PLATFORM}/releases/{release_id}/assets'
        uploaded = json.loads(subprocess.check_output(
            ['gh', 'api', '--method', 'POST', f'{endpoint}?{urlencode({"name": name})}',
             '-H', 'Content-Type: application/octet-stream', '--input', str(WORK / 'assets' / name)], text=True))
        if uploaded['name'] != name or uploaded.get('digest') != 'sha256:' + checksums[name]:
            raise ValueError('Uploaded release asset differs from the approved candidate')
    verify_uploaded_release(release_id, tag, checksums)


def publish(version, source, checksums, release_required=True):
    if not release_required:
        return
    tag = 'v' + version
    prerelease = '-' in version
    marker = f"<!-- k2-platform-artifact sha256:{source['sha256']} -->"
    record = release_record(tag)
    if record and (marker not in record['body'] or record['prerelease'] != prerelease or
                   (prerelease and not record['draft'])):
        raise ValueError('Existing release differs from the approved Platform candidate')
    if not record:
        notes = WORK / 'notes.md'
        command = [sys.executable, ROOT / 'notes-tools/.github/actions/release-notes/render.py',
                   '--repository', PLATFORM, '--source', source['source_commit'], '--version', tag,
                   '--starting-tag', os.environ.get('STARTING_TAG', ''), '--highlights', os.environ.get('HIGHLIGHTS', '')]
        notes.write_text(subprocess.check_output(command, cwd=ROOT, text=True) + '\n' + marker + '\n')
    ensure_tag(tag, source['source_commit'])
    if not record:
        payload = {'tag_name': tag, 'name': tag, 'target_commitish': source['source_commit'],
                   'body': notes.read_text(), 'draft': True, 'prerelease': prerelease}
        record = json.loads(subprocess.check_output(
            ['gh', 'api', '--method', 'POST', f'repos/{PLATFORM}/releases', '--input', '-'],
            input=json.dumps(payload), text=True))
    upload_missing(tag, record, checksums)
    if not prerelease and record['draft']:
        subprocess.run(['gh', 'api', '--method', 'PATCH', f"repos/{PLATFORM}/releases/{record['id']}", '--input', '-'],
                       input=json.dumps({'draft': False}), text=True, check=True)


if __name__ == '__main__':
    receipt = WORK / 'approved.json'
    if sys.argv[1:] == ['verify']:
        source = json.loads(os.environ['PLATFORM_CANDIDATE'])
        version, checksums, required = prepare(source, os.environ['ASSEMBLY_RUN_ID'])
        receipt.write_text(json.dumps(dict(version=version, source=source, checksums=checksums, release_required=required)))
    elif sys.argv[1:] == ['publish']:
        approved = json.loads(receipt.read_text())
        publish(**approved)
        if approved['release_required']:
            record_component_tags(approved['version'], approved['source'])
    else:
        sys.exit('Select verify or publish')
