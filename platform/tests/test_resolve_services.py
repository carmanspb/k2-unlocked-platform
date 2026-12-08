# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise development and version-aware released dependency selection."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

SUPPORT = Path(__file__).resolve().parents[1] / 'build/support'
sys.path.insert(0, str(SUPPORT))
import resolve_services as resolver
import service_package


class ResolveServicesTests(unittest.TestCase):
    def release(self, *, tag='v1.2.3', prerelease=False, draft=False, published_at='2026-01-01T00:00:00Z'):
        return {'draft': draft, 'prerelease': prerelease, 'published_at': published_at,
                'assets': [{'name': resolver.PACKAGE, 'id': 21, 'digest': 'sha256:' + 'a' * 64}],
                'id': 3, 'tag_name': tag}

    def test_stable_requires_a_published_stable_release(self):
        prerelease = self.release(tag='v1.2.3-beta.1', prerelease=True)
        with patch.object(resolver, 'api', return_value=[prerelease]):
            with self.assertRaisesRegex(ValueError, 'published stable Platform Services release'):
                resolver.select_release('1.2.3')

    def test_prerelease_selects_latest_published_eligible_release(self):
        stable = self.release()
        beta = self.release(tag='v1.3.0-beta.1', prerelease=True, published_at='2026-02-01T00:00:00Z')
        draft = self.release(tag='v2.0.0', draft=True, published_at='2026-03-01T00:00:00Z')
        with patch.object(resolver, 'api', return_value=[draft, stable, beta]):
            self.assertEqual(resolver.select_release('0.1.0-alpha.1'), beta)
            self.assertEqual(resolver.select_release('0.1.0'), stable)

    def test_prerelease_rejects_unpublished_draft(self):
        with patch.object(resolver, 'api', return_value=[self.release(draft=True, published_at=None)]):
            with self.assertRaisesRegex(ValueError, 'No published Platform Services release'):
                resolver.select_release('1.2.3-alpha.1')

    def test_latest_eligible_release_must_have_package(self):
        release = dict(self.release(), assets=[])
        with patch.object(resolver, 'api', return_value=[release]):
            with self.assertRaisesRegex(ValueError, 'lacks the ARMv7 package'):
                resolver.published(Path('unused'), '1.2.3')

    def test_published_records_immutable_asset_identity(self):
        release = self.release(tag='v1.2.3-beta.1', prerelease=True)
        with (patch.object(resolver, 'api', side_effect=[[release], {'sha': 'release-sha'}]),
              patch.object(resolver, 'download') as download):
            result = resolver.published(Path('target'), '1.0.0-alpha.1')
        download.assert_called_once_with('releases/assets/21', Path('target'), release['assets'][0]['digest'])
        self.assertEqual(result['tag'], 'v1.2.3-beta.1')
        self.assertEqual(result['source_revision'], 'release-sha')
        self.assertEqual(result['release_id'], 3)
        self.assertEqual(result['channel'], 'release')
        self.assertTrue(result['prerelease'])

    def test_development_uses_exact_locked_run_and_package(self):
        def download(_, destination, expected):
            self.assertEqual(expected, 'archive-sha')
            with zipfile.ZipFile(destination, 'w') as archive:
                archive.writestr(resolver.PACKAGE, b'package')

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            lock = target / 'lock.json'
            lock.write_text(json.dumps({'run_id': 17, 'revision': 'revision',
                                        'sha256': hashlib.sha256(b'package').hexdigest()}))
            run = {'id': 17, 'head_sha': 'revision', 'conclusion': 'success',
                   'path': '.github/workflows/ci.yml'}
            artifact = {'name': resolver.ARTIFACT, 'expired': False, 'id': 25,
                        'digest': 'archive-sha'}
            with (patch.object(resolver, 'LOCK', lock),
                  patch.object(resolver, 'download', download),
                  patch.object(resolver, 'api', side_effect=[run, {'artifacts': [artifact]}]) as api):
                resolver.resolve('development', target / 'resolved')
            api.assert_any_call('actions/runs/17')
            package = target / 'resolved' / resolver.PACKAGE
            record = json.loads((target / 'resolved/resolved.json').read_text())
            self.assertEqual(record['run_id'], 17)
            self.assertEqual(record['source_revision'], 'revision')
            self.assertEqual(record['sha256'], resolver.digest(package))
            with patch.dict('os.environ', {'K2_PLATFORM_SERVICES_METADATA': str(target / 'resolved/resolved.json')}):
                self.assertEqual(service_package.service_digest(package), record['sha256'])
                package.write_bytes(b'corrupt')
                with self.assertRaisesRegex(ValueError, 'selected SHA-256'):
                    service_package.service_digest(package)

    def test_development_rejects_wrong_run_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / 'lock.json'
            lock.write_text(json.dumps({'run_id': 17, 'revision': 'expected', 'sha256': '0' * 64}))
            run = {'id': 17, 'head_sha': 'different', 'conclusion': 'success',
                   'path': '.github/workflows/ci.yml'}
            with patch.object(resolver, 'LOCK', lock), patch.object(resolver, 'api', return_value=run):
                with self.assertRaisesRegex(ValueError, 'does not match'):
                    resolver.development(Path(directory) / 'package.tar.gz')

    def test_download_rejects_missing_digest(self):
        with self.assertRaisesRegex(ValueError, 'no verified SHA-256'):
            resolver.download('releases/assets/1', Path('unused'), None)
