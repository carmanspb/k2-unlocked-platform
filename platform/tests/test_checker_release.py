# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Verify checker publication selection without writing to GitHub."""
import importlib.util
import json
from pathlib import Path
import tempfile
import subprocess
import unittest
from unittest.mock import patch

from tests.git_fixture import isolated_git_environment

SCRIPT = Path(__file__).resolve().parents[2] / '.github/scripts/checker_release.py'
SPEC = importlib.util.spec_from_file_location('checker', SCRIPT)
checker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checker)


class CheckerRelease(unittest.TestCase):
    def test_platform_and_checker_are_separate_stable_channels(self):
        base = dict(draft=False, prerelease=False, published_at='2026-01-01')
        platform = dict(base, tag_name='v2.0.6')
        check = dict(base, tag_name='compatibility-v0.4.1', published_at='2026-01-02')
        rows = [platform, check, dict(check, draft=True, published_at='2026-01-04'),
                dict(check, prerelease=True, published_at='2026-01-05')]
        self.assertIs(checker.latest(rows, 'v'), platform)
        self.assertIs(checker.latest(rows, checker.PREFIX), check)

    def test_kernel_change_without_source_diff_advances_past_existing_tag(self):
        with patch.object(checker, 'git', return_value='same checker sources'):
            key = checker.fingerprint({'kernel.img': 'abc'})
            changed = checker.fingerprint({'kernel.img': 'def'})
        prior = {'input_sha256': key}
        self.assertIsNone(checker.next_tag('0.5.0', prior, key, '0.4.1'))
        self.assertEqual(checker.next_tag('0.4.1', prior, changed, '0.4.1'), 'compatibility-v0.4.2')
        self.assertEqual(checker.next_tag('0.5.0', prior, changed, '0.4.1'), 'compatibility-v0.5.0')

    @isolated_git_environment()
    def test_registry_only_refresh_does_not_advance_checker_version_or_fingerprint(self):
        paths = next(line.split("'", 2)[1].split() for line in
                     (SCRIPT.parents[1] / 'actions/platform-version/action.yml').read_text().splitlines()
                     if "change-path: 'kernel compatibility-check" in line)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            install = root / 'compatibility-check/installer/install.py'
            data = install.with_name('confirmed-hardware.json')
            install.parent.mkdir(parents=True)
            install.write_text('launcher')
            data.write_text('registry one')
            def git(*args):
                return subprocess.check_output(['git', *args], cwd=root, text=True).strip()
            git('init', '-q')
            git('add', '.')
            git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'initial')
            with patch.object(checker, 'git', side_effect=git):
                initial = checker.fingerprint({'kernel.img': 'same'})
                data.write_text('registry two')
                git('add', '.')
                self.assertEqual(checker.fingerprint({'kernel.img': 'same'}), initial)
                self.assertEqual(git('diff', '--cached', '--name-only', '--', *paths), '')
                install.write_text('revised launcher')
                git('add', '.')
                self.assertNotEqual(checker.fingerprint({'kernel.img': 'same'}), initial)
                self.assertEqual(git('diff', '--cached', '--name-only', '--', *paths),
                                 'compatibility-check/installer/install.py')

    def test_full_release_cannot_substitute_another_platform(self):
        source = dict(draft=False, prerelease=False, published_at='2026', tag_name='v2.0.6')
        with patch.object(checker.runpy, 'run_path', return_value={'releases': lambda: [source]}):
            with self.assertRaisesRegex(ValueError, 'differs from selected'):
                checker.prepare(None, None, '0.4.1', 'v2.0.5')

    def test_draft_requires_exact_assets_and_commit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tag = 'compatibility-v0.5.0'
            (root / checker.RECEIPT).write_text(json.dumps(dict(source='abc', tag=tag)))
            for name in checker.layers.BUNDLE:
                (root / name).write_bytes(b'test')
            assets = [dict(name=p.name, state='uploaded', digest='sha256:' + checker.layers.digest(p))
                      for p in root.iterdir()]
            draft = dict(draft=True, prerelease=False, target_commitish='abc', assets=assets, tag_name=tag)
            checker.verify_upload(root, draft)
            for change in (dict(target_commitish='def'), dict(assets=assets[:-1]), dict(draft=False)):
                with self.assertRaises(ValueError):
                    checker.verify_upload(root, {**draft, **change})
