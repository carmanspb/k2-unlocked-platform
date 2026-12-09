# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check the binding between prepared artifacts, assembly inputs, and publication."""
import importlib.util
import json
from pathlib import Path
import sys
import subprocess
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / '.github/scripts/publish-platform.py'
SPEC = importlib.util.spec_from_file_location('platform_publisher', SCRIPT)
publisher = importlib.util.module_from_spec(SPEC)
with patch.dict(sys.modules, candidate_sources=ModuleType('candidate_sources'),
                assembly_gate=ModuleType('assembly_gate')):
    SPEC.loader.exec_module(publisher)


class PlatformPublication(unittest.TestCase):
    def test_same_source_different_zip_cannot_pass_assembly_selection(self):
        source = {'source_commit': 'a' * 40, 'sha256': 'b' * 64, 'artifact_id': 17}
        selection = {'schema_version': 1, 'channel': 'alpha',
                     'platform': {'source': source, 'version': '1.0.0-alpha.2'}}
        publisher.check_selection(selection, source, '1.0.0-alpha.2')
        for altered in (dict(source, sha256='0' * 64), dict(source, artifact_id=18)):
            with self.assertRaisesRegex(ValueError, 'candidate selection'):
                publisher.check_selection(selection, altered, '1.0.0-alpha.2')
        with self.assertRaisesRegex(ValueError, 'candidate selection'):
            publisher.check_selection(selection, source, '1.0.0-beta.2')

    def test_all_platform_inputs_must_match(self):
        source = {'branch': 'main', 'source_commit': 'b' * 40}
        manifest = {'files': {name: str(index) * 64 for index, name in enumerate(publisher.ROLES.values())}}
        assembly = {'schema': 2, 'artifacts': {role: {'repository': publisher.PLATFORM, 'branch': 'main',
                    'revision': source['source_commit'], 'filename': name, 'sha256': manifest['files'][name]}
                    for role, name in publisher.ROLES.items()}}
        publisher.check_assembly(assembly, source, manifest)
        assembly['artifacts']['kernel']['sha256'] = 'wrong kernel'
        with self.assertRaisesRegex(ValueError, 'kernel'):
            publisher.check_assembly(assembly, source, manifest)

    def test_retries_leave_identical_published_assets_and_refuse_mismatch(self):
        record = {'draft': False, 'assets': [{'name': 'rootfs.tar', 'digest': 'sha256:' + '1' * 64}]}
        with patch.object(publisher.subprocess, 'run') as mutate:
            publisher.upload_missing('v1.2.3', record, {'rootfs.tar': '1' * 64})
            with self.assertRaisesRegex(ValueError, 'differ'):
                publisher.upload_missing('v1.2.3', record, {'rootfs.tar': '2' * 64})
            with self.assertRaisesRegex(ValueError, 'lacks'):
                publisher.upload_missing('v1.2.3', record, {'rootfs.tar': '1' * 64, 'missing': '3' * 64})
            mutate.assert_not_called()

    def test_only_stable_is_published_after_verified_uploads(self):
        source = {'source_commit': '0' * 40, 'workflow_commit': '2' * 40, 'sha256': '1' * 64}
        for version in ('1.2.3-alpha.2', '1.2.3-beta.1', '1.2.3'):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as folder:
                prerelease = '-' in version
                record = {'id': 17, 'draft': True, 'prerelease': prerelease,
                          'body': '<!-- k2-platform-artifact sha256:' + source['sha256'] + ' -->'}
                with (patch.object(publisher, 'WORK', Path(folder)),
                      patch.object(publisher, 'release_record', return_value=record),
                      patch.object(publisher, 'ensure_tag') as tag, patch.object(publisher, 'upload_missing') as upload,
                      patch.object(publisher.subprocess, 'run') as run):
                    publisher.publish(version, source, {})
                    tag.assert_called_once_with('v' + version, source['source_commit'])
                    upload.assert_called_once()
                    self.assertEqual(run.call_count, 0 if prerelease else 1)
                    if not prerelease:
                        self.assertIn('repos/' + publisher.PLATFORM + '/releases/17', run.call_args.args[0])
                        self.assertEqual(json.loads(run.call_args.kwargs['input']), {'draft': False})

    def test_notes_and_tag_use_exact_source_instead_of_workflow_commit(self):
        source = {'source_commit': '0' * 40, 'workflow_commit': '2' * 40, 'sha256': '1' * 64}
        for version in ('1.2.3-alpha.1', '1.2.3-beta.1', '1.2.3'):
            with tempfile.TemporaryDirectory() as folder:
                with (patch.object(publisher, 'WORK', Path(folder)),
                      patch.object(publisher, 'release_record', return_value=None) as lookup,
                      patch.object(publisher, 'ensure_tag') as tag,
                      patch.object(publisher, 'upload_missing'),
                      patch.object(publisher.subprocess, 'check_output', side_effect=['Notes', json.dumps({'id': 17, 'draft': True, 'assets': []})]) as notes,
                      patch.object(publisher.subprocess, 'run') as mutate):
                    publisher.publish(version, source, {})
                    command = notes.call_args_list[0].args[0]
                    self.assertEqual(command[command.index('--source') + 1], source['source_commit'])
                    self.assertIn('notes-tools', str(command[1]))
                    tag.assert_called_once_with('v' + version, source['source_commit'])
                    created = json.loads(notes.call_args_list[1].kwargs['input'])
                    self.assertEqual(created['target_commitish'], source['source_commit'])
                    lookup.assert_called_once_with('v' + version)

    def test_preparation_uses_shared_signed_feed_and_promotion_gate(self):
        source = {'branch': 'main', 'source_commit': 'a' * 40, 'workflow': publisher.PREPARE, 'artifact_id': 17}
        manifest = {'files': {name: str(index) * 64 for index, name in enumerate(publisher.ROLES.values())}}
        selection = {'schema_version': 1, 'channel': 'stable', 'platform': {'version': '1.2.3', 'source': source}}
        assembly = {'schema': 2, 'artifacts': {role: {'repository': publisher.PLATFORM, 'branch': 'main',
                    'revision': source['source_commit'], 'filename': name, 'sha256': manifest['files'][name]}
                    for role, name in publisher.ROLES.items()}}
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder) / 'publication'
            with (patch.object(publisher, 'WORK', work),
                  patch.dict('os.environ', PROMOTION_SHA='b' * 40, ASSEMBLY_ARTIFACT_ID='99', ASSEMBLY_RUN_ATTEMPT='1'),
                  patch.object(publisher.candidates, 'download_candidate', return_value=Path('candidate.zip'), create=True),
                  patch.object(publisher.candidates, 'github_json', return_value={'name': 'platform-release-assets'}, create=True),
                  patch.object(publisher, 'unpack_platform', return_value=('1.2.3', manifest, {'payload': 'hash'})),
                  patch.object(publisher.gate, 'verify_assembly', return_value=(selection, assembly, {}), create=True) as gate):
                self.assertEqual(publisher.prepare(source, '123'), ('1.2.3', {'payload': 'hash'}, True))
                gate.assert_called_once_with('123', work / 'assembly', 'b' * 40, '99', '1')

    def test_upload_uses_release_id_and_verifies_exact_asset_inventory(self):
        checksum = '1' * 64
        record = {'id': 17, 'draft': True, 'assets': []}
        asset = {'name': 'rootfs.tar', 'digest': 'sha256:' + checksum}
        with (patch.object(publisher.subprocess, 'check_output', return_value=json.dumps(asset)) as upload,
              patch.object(publisher, 'verify_uploaded_release') as read):
            publisher.upload_missing('v1.2.3', record, {'rootfs.tar': checksum})
            self.assertIn('/releases/17/assets?name=rootfs.tar', upload.call_args.args[0][4])
            read.assert_called_once_with(17, 'v1.2.3', {'rootfs.tar': checksum})

    def test_release_asset_visibility_can_follow_creation_and_upload(self):
        asset = {'name': 'rootfs.tar', 'digest': 'sha256:' + '1' * 64}
        release = {'id': 17, 'tag_name': 'v1.2.3', 'assets': []}
        replies = [
            subprocess.CompletedProcess([], 1, stderr='gh: Not Found (HTTP 404)'),
            subprocess.CompletedProcess([], 0, stdout=json.dumps(release)),
            subprocess.CompletedProcess([], 0, stdout=json.dumps(dict(release, assets=[asset]))),
        ]
        with (patch.object(publisher.subprocess, 'run', side_effect=replies),
              patch.object(publisher.time, 'sleep') as sleep):
            publisher.verify_uploaded_release(17, 'v1.2.3', {'rootfs.tar': '1' * 64})
            self.assertEqual(sleep.call_count, 2)

    def test_stable_platform_records_both_internal_version_tags(self):
        source = {'source_commit': 'a' * 40}
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            (work / 'assets').mkdir()
            (work / 'assets' / publisher.MANIFEST).write_text(json.dumps(
                {'kernel_version': '1.2.3', 'compatibility_version': '2.0.0'}))
            missing = subprocess.CompletedProcess([], 1, stdout='')
            with (patch.object(publisher, 'WORK', work),
                  patch.object(publisher.subprocess, 'run', return_value=missing),
                  patch.object(publisher, 'ensure_tag') as tag):
                publisher.record_component_tags('1.0.0', source)
                self.assertEqual([call.args for call in tag.call_args_list],
                                 [('kernel-v1.2.3', source['source_commit']),
                                  ('compatibility-v2.0.0', source['source_commit'])])
                tag.reset_mock()
                publisher.record_component_tags('1.0.1-alpha.1', source)
                tag.assert_not_called()

    def test_unchanged_platform_creates_no_tag_or_release(self):
        with (patch.object(publisher, 'ensure_tag') as tag,
              patch.object(publisher, 'release_record') as release,
              patch.object(publisher.subprocess, 'run') as run):
            publisher.publish('1.2.3', {}, {}, release_required=False)
            tag.assert_not_called()
            release.assert_not_called()
            run.assert_not_called()
