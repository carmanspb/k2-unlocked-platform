# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise candidate reuse and verification without building on the runner."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / '.github/scripts/build-artifacts.py'
SPEC = importlib.util.spec_from_file_location('platform_ci', SCRIPT)
ci = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ci)


class CandidateReuse(unittest.TestCase):
    def test_kernel_inputs_include_boot_image_packer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared = root / 'shared'
            shared.mkdir()
            packer = shared / 'boot_image.py'
            packer.write_text('# first packer\n')

            def git(*args):
                subprocess.run(['git', *args], cwd=root, check=True, capture_output=True)

            git('init', '-q')
            git('add', 'shared/boot_image.py')
            with patch.object(ci, 'ROOT', root):
                original = ci.fingerprint('kernel')
                packer.write_text('# updated packer\n')
                self.assertNotEqual(ci.fingerprint('kernel'), original)

    def test_uses_only_exact_candidate_inputs_and_preserves_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'kernel/artifacts'
            source = root / 'candidate'
            name = 'kernel/artifacts/shared/kernel.img'
            image = source / name
            image.parent.mkdir(parents=True)
            image.write_bytes(b'verified kernel')
            record = {'input_sha256': 'expected', 'files': {name: ci.digest(image)}, 'source_revision': 'develop-sha'}
            ci.write_json(source / 'build-index.json', {'artifacts': {'kernel': record}})
            with patch.multiple(ci, ROOT=root, CANDIDATE=source, KERNEL=target):
                self.assertFalse(ci.reuse_candidate('kernel', 'changed'))
                self.assertFalse(target.exists())
                self.assertTrue(ci.reuse_candidate('kernel', 'expected'))
                self.assertEqual(ci.read_json(target / 'ci-provenance.json'), record)
                self.assertEqual((root / name).read_bytes(), b'verified kernel')

    def test_corrupt_candidate_does_not_copy_any_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'kernel/artifacts'
            source = root / 'candidate'
            name = 'kernel/artifacts/shared/kernel.img'
            image = source / name
            image.parent.mkdir(parents=True)
            image.write_bytes(b'corrupt kernel')
            record = {'input_sha256': 'expected', 'files': {name: 'wrong'}, 'source_revision': 'develop-sha'}
            ci.write_json(source / 'build-index.json', {'artifacts': {'kernel': record}})
            with patch.multiple(ci, ROOT=root, CANDIDATE=source, KERNEL=target):
                with self.assertRaisesRegex(ValueError, 'failed verification'):
                    ci.reuse_candidate('kernel', 'expected')
                self.assertFalse(target.exists())

    def test_export_identity_does_not_require_git(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(ci, 'ROOT', Path(directory)):
            self.assertEqual(ci.build_identity(), {'source_revision': None, 'build_label': 'exported'})
