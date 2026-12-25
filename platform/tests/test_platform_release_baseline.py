"""Retain exact Platform payloads for documentation-only release preparation."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / '.github/scripts/platform-release-baseline.py'
SPEC = importlib.util.spec_from_file_location('platform_baseline', SCRIPT)
baseline = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(baseline)


class PlatformReleaseBaseline(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.git('init', '-q')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.change('platform/source.py', 'initial')
        self.original = self.git('rev-parse', 'HEAD')
        self.git('tag', 'v1.2.3-alpha.1')
        self.payloads = {name: name.encode() for name in baseline.PAYLOADS | set(baseline.COMPAT)}
        hashes = {name: self.hash(data) for name, data in self.payloads.items()}
        self.manifest = {'schema': 1, 'platform_version': '1.2.3-alpha.1', 'source_revision': self.original,
            'files': {name: hashes[name] for name in baseline.PAYLOADS},
            'compatibility_check': {'source_revision': self.original, 'files': {
                'compatibility-check/artifacts/compatibility-bundle/' + name: hashes[name] for name in baseline.COMPAT}}}
        self.record = {'tag_name': 'v1.2.3-alpha.1', 'prerelease': True, 'draft': True, 'assets': []}
        self.refresh()

    def hash(self, data):
        import hashlib
        return hashlib.sha256(data).hexdigest()

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root, text=True).strip()

    def change(self, name, value):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value)
        self.git('add', name)
        self.git('commit', '-qm', 'change')

    def refresh(self):
        self.payloads['distribution-assets.json'] = (json.dumps(self.manifest) + '\n').encode()
        self.record['assets'] = [{'id': index, 'name': name, 'digest': 'sha256:' + self.hash(value)}
                                 for index, (name, value) in enumerate(self.payloads.items())]

    def download(self, asset, destination):
        data = self.payloads[asset['name']]
        self.assertEqual(asset['digest'], 'sha256:' + self.hash(data))
        destination.write_bytes(data)

    def select(self, channel='alpha', records=None):
        with (patch.object(baseline, 'ROOT', self.root),
              patch.object(baseline, 'releases', return_value=records or [self.record]),
              patch.object(baseline, 'download', side_effect=self.download)):
            return baseline.select('1.2.3', channel, self.git('rev-parse', 'HEAD'), self.root / 'reused')

    def test_kernel_baseline_uses_shipped_version_and_newest_matching_commit(self):
        first = self.original
        self.change('kernel/source.c', 'updated kernel')
        second = self.git('rev-parse', 'HEAD')
        self.git('tag', 'v1.2.3-beta.2')
        records = []
        for tag, commit, kernel in [
            ('v1.2.3-alpha.1', first, '1.0.1'),
            ('v1.2.3-beta.2', second, '1.1.0'),
            ('v1.2.3-beta.1', first, '1.1.0'),
        ]:
            blob = json.dumps(dict(self.manifest, source_revision=commit,
                                   platform_version=tag[1:], kernel_version=kernel)).encode()
            records.append({'tag_name': tag, 'prerelease': True, 'draft': True,
                            'target_commitish': commit, 'assets': [
                                {'name': 'distribution-assets.json', 'size': len(blob), 'blob': blob}]})
        with (patch.object(baseline, 'ROOT', self.root),
              patch.object(baseline, 'releases', return_value=records),
              patch.object(baseline, 'download', side_effect=lambda asset, path: path.write_bytes(asset['blob']))):
            self.assertEqual(baseline.latest_kernel_baseline(second), ('1.1.0', second))
            self.assertEqual(baseline.latest_kernel_baseline(first), ('1.1.0', first))

    def test_kernel_version_change_prevents_reusing_platform_assets(self):
        self.manifest['kernel_version'] = '1.1.0'
        self.refresh()
        with (patch.object(baseline, 'ROOT', self.root),
              patch.object(baseline, 'releases', return_value=[self.record]),
              patch.object(baseline, 'download', side_effect=self.download)):
            self.assertEqual(baseline.select('1.2.3', 'alpha', self.original,
                                             self.root / 'reused', '1.2.0'), '')
            self.assertFalse((self.root / 'reused').exists())

    def test_docs_after_first_alpha_retain_version_and_all_original_bytes(self):
        self.change('docs/release.md', 'documentation')
        self.change('.github/workflows/build.yml', 'CI-only')
        self.change('platform/tests/test_only.py', 'test-only')
        self.change('compatibility-check/developer/audit.py', 'developer-only')
        self.assertEqual(self.select(), '1.2.3-alpha.1')
        restored = json.loads((self.root / 'reused/distribution-assets.json').read_text())
        self.assertFalse(restored['release_required'])
        self.assertEqual(restored['source_revision'], self.git('rev-parse', 'HEAD'))
        self.assertEqual(restored['prepared_from']['source_revision'], self.original)
        self.assertEqual(restored['compatibility_check'], self.manifest['compatibility_check'])
        for name in baseline.PAYLOADS | set(baseline.COMPAT):
            self.assertEqual((self.root / 'reused' / name).read_bytes(), self.payloads[name])

    def test_compatibility_only_changes_require_platform_release(self):
        self.change('compatibility-check/installer/install.py', 'compatibility only')
        self.assertEqual(self.select(), '')

    def test_runtime_kernel_checker_and_tools_changes_require_release(self):
        for name in ('platform/source.py', 'kernel/configs/kernel.config', 'compatibility-check/runtime/stock-boot-template',
                     'shared/tool.py'):
            with self.subTest(name=name):
                self.change(name, 'changed')
                self.assertEqual(self.select(), '')
                self.assertFalse((self.root / 'reused').exists())

    def test_beta_does_not_consume_an_alpha_identity(self):
        self.assertEqual(self.select('beta'), '')

    def test_stable_unchanged_retains_exact_published_version(self):
        self.git('tag', 'v1.2.3')
        self.manifest['platform_version'] = '1.2.3'
        self.record.update(tag_name='v1.2.3', prerelease=False, draft=False)
        self.refresh()
        self.change('README.md', 'documentation')
        self.assertEqual(self.select('stable'), '1.2.3')

    def test_stable_draft_reserves_only_its_own_version(self):
        self.git('tag', 'v1.2.3')
        self.record.update(tag_name='v1.2.3', prerelease=False, target_commitish=self.original)
        for published in (None, '2026-12-24T22:10:30Z'):
            self.record['published_at'] = published
            with self.assertRaisesRegex(ValueError, 'reserved'):
                self.select('stable')
        self.change('platform/build/build-platform.py', 'updated rootfs recipe')
        with (patch.object(baseline, 'ROOT', self.root),
              patch.object(baseline, 'releases', return_value=[self.record])):
            self.assertEqual(baseline.select('1.2.4', 'stable', self.git('rev-parse', 'HEAD'), self.root / 'reused'), '')
        self.assertFalse((self.root / 'reused').exists())

    def test_tag_without_stable_release_cannot_be_rebuilt(self):
        self.git('tag', 'v1.2.3')
        with self.assertRaisesRegex(ValueError, 'tag exists'):
            self.select('stable')

    def test_existing_stable_version_cannot_be_rebuilt_after_payload_change(self):
        self.git('tag', 'v1.2.3')
        self.manifest['platform_version'] = '1.2.3'
        self.record.update(tag_name='v1.2.3', prerelease=False, draft=False)
        self.refresh()
        self.change('platform/source.py', 'new input')
        with self.assertRaisesRegex(ValueError, 'new Platform version'):
            self.select('stable')
        with self.assertRaisesRegex(ValueError, 'Multiple'):
            self.select('stable', [self.record, self.record])

    def test_newest_candidate_change_does_not_downgrade_to_older_matching_payload(self):
        latest = deepcopy(self.record)
        latest['tag_name'] = 'v1.2.3-alpha.2'
        with patch.object(baseline, 'restore', return_value=False) as restore:
            self.assertEqual(self.select(records=[self.record, latest]), '')
            self.assertEqual(restore.call_count, 1)
            self.assertEqual(restore.call_args.args[0]['tag_name'], latest['tag_name'])

    def test_manifest_source_must_equal_the_prior_tag(self):
        self.change('README.md', 'documentation')
        self.manifest['source_revision'] = self.git('rev-parse', 'HEAD')
        self.refresh()
        with self.assertRaisesRegex(ValueError, 'canonical release tag'):
            self.select()

    def test_payload_must_match_the_full_prior_manifest(self):
        self.payloads['rootfs.tar'] = b'changed rootfs'
        self.refresh()
        with self.assertRaisesRegex(ValueError, 'full manifest'):
            self.select()

    def test_missing_or_unexpected_prior_files_are_rejected(self):
        self.record['assets'].pop()
        with self.assertRaisesRegex(ValueError, 'ambiguous|incomplete'):
            self.select()

    def major_plan(self, previous='1.2.3'):
        with (patch.object(baseline, 'ROOT', self.root),
              patch.object(baseline, 'releases', return_value=[self.record]),
              patch.object(baseline, 'download', side_effect=self.download)):
            return baseline.approved_plan(previous, self.git('rev-parse', 'HEAD'), self.root / 'plan')

    def approve_major(self):
        self.git('tag', 'v2.0.0-alpha.1', self.original)
        self.record['tag_name'] = 'v2.0.0-alpha.1'
        self.manifest['platform_version'] = '2.0.0-alpha.1'
        self.refresh()

    def test_approved_major_survives_docs_and_preserves_exact_existing_candidate(self):
        self.approve_major()
        self.change('docs/release.md', 'updated docs')
        planned = self.major_plan()
        self.assertEqual(planned, '2.0.0')
        with (patch.object(baseline, 'ROOT', self.root),
              patch.object(baseline, 'releases', return_value=[self.record]),
              patch.object(baseline, 'download', side_effect=self.download)):
            self.assertEqual(baseline.select(planned, 'alpha', self.git('rev-parse', 'HEAD'), self.root / 'reused'),
                             '2.0.0-alpha.1')
        manifest = json.loads((self.root / 'reused/distribution-assets.json').read_text())
        self.assertFalse(manifest['release_required'])
        self.assertEqual((self.root / 'reused/rootfs.tar').read_bytes(), self.payloads['rootfs.tar'])

    def test_initial_major_plan_is_recovered_before_any_stable_tag(self):
        self.approve_major()
        self.assertEqual(self.major_plan(previous=''), '2.0.0')

    def test_runtime_change_keeps_approved_major_but_requires_new_candidate_bytes(self):
        self.approve_major()
        self.change('shared/build-input.py', 'real input change')
        self.assertEqual(self.major_plan(), '2.0.0')
        with (patch.object(baseline, 'ROOT', self.root),
              patch.object(baseline, 'releases', return_value=[self.record]),
              patch.object(baseline, 'download', side_effect=self.download)):
            self.assertEqual(baseline.select('2.0.0', 'alpha', self.git('rev-parse', 'HEAD'), self.root / 'reused'), '')

    def test_stable_major_baseline_retires_the_candidate_plan(self):
        self.approve_major()
        self.assertEqual(self.major_plan(previous='2.0.0'), '')

    def test_major_plan_requires_exact_tag_source_and_manifest_asset_hashes(self):
        self.approve_major()
        self.record['assets'][0]['digest'] = 'sha256:' + '0' * 64
        with self.assertRaisesRegex(ValueError, 'full manifest'):
            self.major_plan()
        self.refresh()
        self.change('README.md', 'later docs')
        self.manifest['source_revision'] = self.git('rev-parse', 'HEAD')
        self.refresh()
        with self.assertRaisesRegex(ValueError, 'canonical release tag'):
            self.major_plan()

    def test_legacy_release_without_full_manifest_does_not_approve_a_major(self):
        self.record['assets'] = []
        self.assertEqual(self.major_plan(previous=''), '')

    def test_unrelated_partially_uploaded_major_draft_cannot_block_older_source(self):
        self.approve_major()
        self.change('shared/future.py', 'future build input')
        future = self.git('rev-parse', 'HEAD')
        self.git('tag', '-f', 'v2.0.0-alpha.1', future)
        self.manifest['source_revision'] = future
        self.refresh()
        self.record['assets'] = [asset for asset in self.record['assets'] if asset['name'] == 'distribution-assets.json']
        self.git('checkout', '-q', '--detach', self.original)
        resolver = SimpleNamespace(stable_source=lambda *args: (_ for _ in ()).throw(ValueError('Not a promotion')))
        with patch.dict(sys.modules, candidate_sources=resolver):
            self.assertEqual(self.major_plan(), '')
