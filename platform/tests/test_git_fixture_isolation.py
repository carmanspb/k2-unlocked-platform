# SPDX-License-Identifier: GPL-3.0-only
"""Git-backed regression fixtures must not write to their calling checkout."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tests.git_fixture import isolated_git_environment


FIXTURE_TESTS = (
    'test_scribbler.ScribblerTriggers.test_actual_git_diff_handles_renamed_kernel_inputs',
    'test_build_version.PlatformVersion.test_component_bootstrap_and_stable_tag_are_independent',
    'test_build_version.PlatformVersion.test_source_export_requires_explicit_version_and_checkout_can_use_tag',
    'test_checker_release.CheckerRelease.test_registry_only_refresh_does_not_advance_checker_version_or_fingerprint',
    'test_ci_artifacts.CandidateReuse.test_kernel_inputs_include_boot_image_packer',
    'test_ci_artifacts.CandidateReuse.test_splash_changes_invalidate_only_the_platform_layer',
    'test_ci_artifacts.CandidateReuse.test_runtime_policy_change_invalidates_only_runtime_layer_fingerprints',
    'test_ci_artifacts.StageFingerprints.test_embedded_boot_selection_invalidates_bundle_not_kernel',
    'test_ci_artifacts.StageFingerprints.test_registry_only_update_reuses_exact_compatibility_bundle',
    'test_platform_release_baseline.PlatformReleaseBaseline',
)


def git(root, *args):
    return subprocess.check_output(['git', *args], cwd=root, text=True).strip()


def snapshot(root):
    # Read files directly; even git status may refresh and rewrite the index.
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob('*') if path.is_file()}


class GitFixtureIsolation(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(directory)
        self.outer = self.root / 'outer'
        self.outer.mkdir()
        with isolated_git_environment():
            self.local_vars = git(self.outer, 'rev-parse', '--local-env-vars').splitlines()
            git(self.outer, 'init', '-q')
            git(self.outer, 'config', 'user.name', 'Outer Owner')
            git(self.outer, 'config', 'user.email', 'outer@example.invalid')
            tracked = self.outer / 'owner.txt'
            tracked.write_text('original\n')
            git(self.outer, 'add', '.')
            git(self.outer, 'commit', '-qm', 'owner commit')
            git(self.outer, 'tag', 'owner-tag')
            tracked.write_text('staged owner change\n')
            git(self.outer, 'add', 'owner.txt')
            tracked.write_text('unstaged owner change\n')
        (self.outer / 'untracked.txt').write_text('owner data\n')
        self.before = snapshot(self.outer)

    def hostile_env(self):
        gitdir = self.outer / '.git'
        global_config = self.root / 'host-global.conf'
        system_config = self.root / 'host-system.conf'
        for file in (global_config, system_config):
            file.write_text('[user]\nname = Host Identity\nemail = host@example.invalid\n')
        return dict(GIT_DIR=str(gitdir), GIT_WORK_TREE=str(self.outer),
                    GIT_INDEX_FILE=str(gitdir / 'index'),
                    GIT_COMMON_DIR=str(gitdir), GIT_OBJECT_DIRECTORY=str(gitdir / 'objects'),
                    GIT_CONFIG_COUNT='2', GIT_CONFIG_KEY_0='user.name',
                    GIT_CONFIG_VALUE_0='Injected Identity', GIT_CONFIG_KEY_1='user.email',
                    GIT_CONFIG_VALUE_1='injected@example.invalid',
                    GIT_CONFIG_PARAMETERS="'user.name'='Parameter Identity'",
                    GIT_CONFIG_GLOBAL=str(global_config), GIT_CONFIG_SYSTEM=str(system_config),
                    GIT_CONFIG_NOSYSTEM='0', GIT_AUTHOR_NAME='Host Author',
                    GIT_AUTHOR_EMAIL='author@example.invalid', GIT_COMMITTER_NAME='Host Committer',
                    GIT_COMMITTER_EMAIL='committer@example.invalid')

    def test_clean_git_environment_and_restoration(self):
        hostile = dict.fromkeys(self.local_vars, 'hostile')
        hostile.update(self.hostile_env())
        with patch.dict(os.environ, hostile):
            before = dict(os.environ)
            with isolated_git_environment():
                self.assertEqual({key for key in os.environ if key.startswith('GIT_')},
                                 {'GIT_CONFIG_NOSYSTEM', 'GIT_CONFIG_GLOBAL'})
                self.assertEqual(os.environ['GIT_CONFIG_NOSYSTEM'], '1')
                self.assertEqual(os.environ['GIT_CONFIG_GLOBAL'], os.devnull)
                inner = self.root / 'inner'
                inner.mkdir()
                git(inner, 'init', '-q')
                git(inner, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                    'commit', '--allow-empty', '-qm', 'fixture commit')
                git(inner, 'tag', 'fixture-tag')
                self.assertEqual(git(inner, 'rev-parse', '--show-toplevel'), str(inner))
                self.assertEqual(git(inner, 'tag'), 'fixture-tag')
                self.assertEqual(git(inner, 'log', '-1', '--format=%an <%ae>|%cn <%ce>'),
                                 'Fixture <fixture@example.invalid>|Fixture <fixture@example.invalid>')
            self.assertEqual(dict(os.environ), before)
        self.assertEqual(snapshot(self.outer), self.before)

    def test_all_git_fixtures_preserve_the_outer_repository(self):
        loader = unittest.TestLoader()
        suite = loader.loadTestsFromNames(FIXTURE_TESTS)
        result = unittest.TestResult()
        with patch.dict(os.environ, self.hostile_env()):
            before = dict(os.environ)
            suite.run(result)
            self.assertEqual(dict(os.environ), before)
        self.assertEqual(snapshot(self.outer), self.before)
        self.assertGreaterEqual(result.testsRun, len(FIXTURE_TESTS))
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)
