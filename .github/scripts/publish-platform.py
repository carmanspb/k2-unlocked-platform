# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Publish the exact Platform archive exercised by the promoted firmware assembly."""
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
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
        if source['branch'] != branch:
            raise ValueError(f'Platform {version} must originate on {branch}')
        expected = set(ROLES.values()) | set(COMPAT) | {MANIFEST}
        if 'layers' in manifest:
            expected.add('diagnostic-userspace.tar.gz')
        if set(files) != expected:
            raise ValueError('Unexpected or incomplete Platform asset set')
        output.mkdir()
        for name, info in files.items():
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
    for component in ('kernel',):
        component_version = checked_version(manifest[component + '_version'])
        if '-' in component_version:
            raise ValueError('Component baselines must be stable versions')
        tag = component + '-v' + component_version
        existing = subprocess.run(['git', 'rev-parse', '--verify', '--quiet', f'refs/tags/{tag}^{{commit}}'],
                                  cwd=ROOT, capture_output=True, text=True)
        if existing.returncode == 0:
            subprocess.run(['git', 'merge-base', '--is-ancestor', existing.stdout.strip(), revision],
                           cwd=ROOT, check=True)
        elif existing.returncode == 1:
            ensure_tag(tag, revision)
        else:
            existing.check_returncode()


def publish_compatibility(version, source):
    if '-' in version:
        return
    manifest = json.loads((WORK / 'assets' / MANIFEST).read_text())
    compatibility = checked_version(manifest['compatibility_version'])
    tag = 'compatibility-v' + compatibility
    record = release_record(tag)
    if record and not record['draft']:
        remote = {asset['name']: asset.get('digest') for asset in record['assets']}
        # Independent releases remain immutable; reused bundle bytes must match.
        for name in COMPAT:
            if remote.get(name) != 'sha256:' + candidates.digest(WORK / 'assets' / name):
                raise ValueError('Existing Compatibility Check release differs from the Platform bundle')
        return
    tools = runpy.run_path(str(ROOT / '.github/scripts/compatibility-release.py'))
    folder = WORK / 'compatibility'
    tools['stage_assets'](WORK / 'assets', folder, manifest, compatibility)
    previous = subprocess.run(['git', 'describe', '--tags', '--abbrev=0', '--match',
                               'compatibility-v[0-9]*', '--exclude', '*-alpha.*', '--exclude', '*-beta.*',
                               source['source_commit']], cwd=ROOT, capture_output=True, text=True)
    command = [sys.executable, ROOT / 'notes-tools/.github/actions/release-notes/render.py',
               '--repository', PLATFORM, '--source', source['source_commit'], '--version', tag]
    if previous.returncode == 0 and previous.stdout.strip() != tag:
        command.extend(['--starting-tag', previous.stdout.strip()])
    notes = WORK / 'compatibility-notes.md'
    notes.write_text(subprocess.check_output(command, cwd=ROOT, text=True))
    # Reusable workflow callers may run in the distribution repository.
    os.environ['GITHUB_REPOSITORY'] = PLATFORM
    tools['publish'](folder, compatibility, source['source_commit'], notes)


def upload_missing(tag, record, checksums):
    remote = {a['name']: a.get('digest') for a in record['assets']}
    if any(name not in checksums or sha != 'sha256:' + checksums[name] for name, sha in remote.items()):
        raise ValueError('Existing release assets differ from the approved candidate')
    missing = sorted(checksums.keys() - remote.keys())
    if missing:
        if not record['draft']:
            raise ValueError('Published release lacks approved candidate assets')
        subprocess.run(['gh', 'release', 'upload', tag, '--repo', PLATFORM,
                        *(str(WORK / 'assets' / name) for name in missing)], check=True)
        uploaded = release_record(tag)
        if {a['name']: a['digest'] for a in uploaded['assets']} != {k: 'sha256:' + v for k, v in checksums.items()}:
            raise ValueError('Uploaded release assets differ from the approved candidate')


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
        flags = ['--prerelease'] if prerelease else []
        subprocess.run(['gh', 'release', 'create', tag, '--repo', PLATFORM, '--verify-tag', '--draft',
                        '--title', tag, '--target', source['source_commit'], '--notes-file', notes, *flags], check=True)
        record = release_record(tag)
    upload_missing(tag, record, checksums)
    if not prerelease and record['draft']:
        subprocess.run(['gh', 'release', 'edit', tag, '--repo', PLATFORM, '--draft=false'], check=True)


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
            publish_compatibility(approved['version'], approved['source'])
    else:
        sys.exit('Select verify or publish')
