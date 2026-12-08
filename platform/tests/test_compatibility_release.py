"""Independent Compatibility Check release identity and asset checks."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('compatibility_release', ROOT / '.github/scripts/compatibility-release.py')
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)


class CompatibilityReleaseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.git('init', '-q')
        self.git('config', 'user.name', 'CI Test')
        self.git('config', 'user.email', 'test@example.invalid')
        self.original = self.change('compatibility-check/build.py')

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root, text=True).strip()

    def change(self, path):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text('change')
        self.git('add', path)
        self.git('commit', '-qm', path)
        return self.git('rev-parse', 'HEAD')

    def draft(self):
        return {'tag_name': 'compatibility-v1.0.0-alpha.1', 'target_commitish': self.original,
                'draft': True, 'prerelease': True,
                'assets': [{'name': name} for name in (*release.ASSETS, release.METADATA)]}

    def test_only_compatibility_or_kernel_changes_invalidate_draft(self):
        with patch.object(release, 'ROOT', self.root):
            for path in ('docs/help.md', '.github/workflows/ci.yml', 'platform/source.py'):
                current = self.change(path)
                self.assertEqual(release.existing_version('1.0.0', 'alpha', current, [self.draft()]),
                                 '1.0.0-alpha.1')
            current = self.change('kernel/configs/shared.config')
            self.assertEqual(release.existing_version('1.0.0', 'alpha', current, [self.draft()]), '')

    def test_asset_manifest_binds_all_selected_bytes(self):
        source = self.root / 'source'
        source.mkdir()
        for name in release.ASSETS:
            (source / name).write_text(name)
        manifest = {'source_revision': self.original, 'kernel_version': '1.0.1',
                    'layers': {}, 'compatibility_rootfs_manifest': '{}'}
        destination = self.root / 'release'
        release.stage_assets(source, destination, manifest, '1.0.0-alpha.1')
        self.assertEqual(release.validate_assets(destination, '1.0.0-alpha.1', self.original)['kernel_version'],
                         '1.0.1')
        (destination / 'kernel-test.zip').write_text('different')
        with self.assertRaisesRegex(ValueError, 'assets differ'):
            release.validate_assets(destination, '1.0.0-alpha.1', self.original)


if __name__ == '__main__':
    unittest.main()
