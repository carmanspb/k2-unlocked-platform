# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check the binding between prepared artifacts, assembly inputs, and publication."""
import importlib.util
from pathlib import Path
import sys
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
                record = {'draft': True, 'prerelease': prerelease,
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
                        self.assertIn('--draft=false', run.call_args.args[0])

    def test_notes_and_tag_use_exact_source_instead_of_workflow_commit(self):
        source = {'source_commit': '0' * 40, 'workflow_commit': '2' * 40, 'sha256': '1' * 64}
        for version in ('1.2.3-alpha.1', '1.2.3-beta.1', '1.2.3'):
            with tempfile.TemporaryDirectory() as folder:
                with (patch.object(publisher, 'WORK', Path(folder)),
                      patch.object(publisher, 'release_record', side_effect=[None, {'draft': True}]),
                      patch.object(publisher, 'ensure_tag') as tag,
                      patch.object(publisher, 'upload_missing'),
                      patch.object(publisher.subprocess, 'check_output', return_value='Notes') as notes,
                      patch.object(publisher.subprocess, 'run') as mutate):
                    publisher.publish(version, source, {})
                    command = notes.call_args.args[0]
                    self.assertEqual(command[command.index('--source') + 1], source['source_commit'])
                    self.assertIn('notes-tools', str(command[1]))
                    tag.assert_called_once_with('v' + version, source['source_commit'])
                    created = next(call.args[0] for call in mutate.call_args_list if call.args[0][1:3] == ['release', 'create'])
                    self.assertEqual(created[created.index('--target') + 1], source['source_commit'])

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

    def test_unchanged_platform_creates_no_tag_or_release(self):
        with (patch.object(publisher, 'ensure_tag') as tag,
              patch.object(publisher, 'release_record') as release,
              patch.object(publisher.subprocess, 'run') as run):
            publisher.publish('1.2.3', {}, {}, release_required=False)
            tag.assert_not_called()
            release.assert_not_called()
            run.assert_not_called()
