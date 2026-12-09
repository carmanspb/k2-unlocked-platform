"""Prove forced recovery cannot replace bytes under an existing Platform version."""

import json
from pathlib import Path
import runpy
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / '.github/scripts/verify-retained-platform-assets.py'
verify = runpy.run_path(str(SCRIPT))['verify']
NAMES = ['rootfs.tar', 'kernel-bundle.tar', 'platform-tools.tar',
         'kernel-test.py', 'kernel-test.zip', 'kernel-test.zip.sha256']


class ImmutablePlatformAssets(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.original, self.rebuilt = (Path(self.directory.name) / name for name in ('old', 'new'))
        self.original.mkdir()
        self.rebuilt.mkdir()
        self.manifest = {'release_required': False, 'platform_version': '1.2.3', 'source_revision': 'a' * 40,
                         'compatibility_check': {'source_revision': 'b' * 40},
                         'prepared_from': {'release_tag': 'v1.2.3'}}
        for root in (self.original, self.rebuilt):
            for name in NAMES:
                (root / name).write_bytes(name.encode())
            (root / 'distribution-assets.json').write_text(json.dumps(self.manifest))

    def test_identical_forced_outputs_keep_original_manifest_and_qualification(self):
        changed = dict(self.manifest, compatibility_check={'source_revision': 'a' * 40})
        (self.rebuilt / 'distribution-assets.json').write_text(json.dumps(changed))
        verify(self.original, self.rebuilt)
        self.assertEqual((self.original / 'distribution-assets.json').read_bytes(),
                         (self.rebuilt / 'distribution-assets.json').read_bytes())

    def test_every_required_payload_is_immutable(self):
        for name in NAMES:
            with self.subTest(name=name):
                (self.rebuilt / name).write_bytes(b'different rebuild bytes')
                with self.assertRaisesRegex(ValueError, 'immutable Platform asset bytes'):
                    verify(self.original, self.rebuilt)
                (self.rebuilt / name).write_bytes(name.encode())

    def test_missing_or_additional_payload_is_rejected(self):
        (self.rebuilt / 'unexpected').write_bytes(b'extra')
        with self.assertRaisesRegex(ValueError, 'complete release asset inventory'):
            verify(self.original, self.rebuilt)

    def test_changed_version_or_selected_source_is_rejected(self):
        for field in ('platform_version', 'source_revision', 'release_required'):
            (self.rebuilt / 'distribution-assets.json').write_text(json.dumps(dict(self.manifest, **{field: 'changed'})))
            with self.assertRaisesRegex(ValueError, 'exact selected Platform identity'):
                verify(self.original, self.rebuilt)
