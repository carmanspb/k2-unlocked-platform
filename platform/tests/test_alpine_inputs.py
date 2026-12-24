# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""The retained sources must obey the same pins as a fresh download."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('alpine_inputs', ROOT / '.github/scripts/alpine_inputs.py')
archive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(archive)


class AlpineInputs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.snapshot = self.root / 'blobs'
        self.downloads = self.root / 'downloads'
        self.data = b'original package'
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.pin = {'file': 'test.apk', 'sha256': self.sha,
                    'url': 'https://dl-cdn.alpinelinux.org/alpine/test.apk'}
        self.records = {('alpine', 'test.apk'): self.pin}

    def test_lock_coverage_and_stable_identity(self):
        records = archive.inputs(archive.PROFILE)
        for lock, folder in [('alpine', 'alpine'), ('media-runtime', 'alpine'),
                             ('python-build-apks', 'wheel-apks')]:
            data = json.loads((archive.PROFILE / (lock + '.lock.json')).read_text())
            items = data if isinstance(data, list) else data['packages']
            for item in items:
                self.assertEqual(records[folder, item['file']], item)
        self.assertTrue(any(name.endswith('.tar.gz') for _, name in records))
        self.assertEqual(archive.identity(records), archive.identity(dict(reversed(records.items()))))
        before = archive.identity(self.records)
        self.pin['sha256'] = '0' * 64
        self.assertNotEqual(before, archive.identity(self.records))

    def test_restore_after_upstream_removal(self):
        with patch('build_cache.download', side_effect=lambda url, out: out.write(self.data)):
            archive.transfer(self.records, self.snapshot, self.downloads, True)
        self.pin['url'] = 'https://invalid.invalid/gone'
        archive.transfer(self.records, self.snapshot, self.downloads, False)
        self.assertEqual((self.downloads / 'alpine/test.apk').read_bytes(), self.data)

    def test_bad_download_is_never_archived(self):
        with patch('build_cache.download', side_effect=lambda url, out: out.write(b'changed')):
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                archive.transfer(self.records, self.snapshot, self.downloads, True)
        self.assertFalse(list(self.snapshot.iterdir()))

    def test_reject_missing_corrupt_or_symlinked_blobs(self):
        self.snapshot.mkdir()
        blob = self.snapshot / self.sha
        for case in ('missing', 'corrupt', 'symlink'):
            if case == 'corrupt':
                blob.write_bytes(b'changed')
            if case == 'symlink':
                blob.unlink()
                blob.symlink_to(__file__)
            with self.subTest(case=case), self.assertRaises(ValueError):
                archive.transfer(self.records, self.snapshot, self.downloads, False)
        self.assertFalse(self.downloads.exists())
