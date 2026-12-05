# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise the development and stable dependency selection contracts."""
import json
from pathlib import Path
import subprocess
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
    def test_stable_requires_a_published_release(self):
        with patch.object(resolver, 'api', side_effect=subprocess.CalledProcessError(1, 'gh')):
            with self.assertRaisesRegex(ValueError, 'stable Platform Services release'):
                resolver.stable(Path('unused'))

    def test_latest_stable_must_have_package(self):
        release = {'draft': False, 'prerelease': False, 'assets': []}
        with patch.object(resolver, 'api', return_value=release):
            with self.assertRaisesRegex(ValueError, 'lacks the ARMv7 package'):
                resolver.stable(Path('unused'))

    def test_stable_records_immutable_asset_identity(self):
        asset = {'name': resolver.PACKAGE, 'id': 21, 'digest': 'sha256:' + 'a' * 64}
        release = {'draft': False, 'prerelease': False, 'assets': [asset],
                   'id': 3, 'tag_name': 'v1.2.3'}
        with patch.object(resolver, 'api', side_effect=[release, {'sha': 'release-sha'}]), patch.object(resolver, 'download') as download:
            result = resolver.stable(Path('target'))
        download.assert_called_once_with('releases/assets/21', Path('target'), asset['digest'])
        self.assertEqual(result['tag'], 'v1.2.3')
        self.assertEqual(result['source_revision'], 'release-sha')
        self.assertEqual(result['release_id'], 3)

    def test_development_records_verified_package_digest(self):
        def download(_, destination, expected):
            self.assertEqual(expected, 'archive-sha')
            with zipfile.ZipFile(destination, 'w') as archive:
                archive.writestr(resolver.PACKAGE, b'package')

        run = {'id': 17, 'head_sha': 'revision', 'path': '.github/workflows/ci.yml'}
        artifact = {'name': resolver.ARTIFACT, 'expired': False, 'id': 25, 'digest': 'archive-sha'}
        with tempfile.TemporaryDirectory() as directory, patch.object(resolver, 'download', download):
            target = Path(directory)
            with patch.object(resolver, 'api', side_effect=[{'workflow_runs': [run]}, {'artifacts': [artifact]}]):
                resolver.resolve('development', target)
            record = json.loads((target / 'resolved.json').read_text())
            self.assertEqual(record['run_id'], 17)
            self.assertEqual(record['source_revision'], 'revision')
            self.assertEqual(record['sha256'], resolver.digest(target / resolver.PACKAGE))
            with patch.dict('os.environ', {'K2_PLATFORM_SERVICES_METADATA': str(target / 'resolved.json')}):
                self.assertEqual(service_package.service_digest(target / resolver.PACKAGE), record['sha256'])
                (target / resolver.PACKAGE).write_bytes(b'corrupt')
                with self.assertRaisesRegex(ValueError, 'selected SHA-256'):
                    service_package.service_digest(target / resolver.PACKAGE)

    def test_download_rejects_missing_digest(self):
        with self.assertRaisesRegex(ValueError, 'no verified SHA-256'):
            resolver.download('releases/assets/1', Path('unused'), None)
