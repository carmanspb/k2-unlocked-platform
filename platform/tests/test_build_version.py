# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check calculated, initially assigned and manually approved Platform versions."""
from pathlib import Path
import os
import runpy
import textwrap
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tests.git_fixture import isolated_git_environment

ROOT = Path(__file__).resolve().parents[2]
version = runpy.run_path(str(ROOT / '.github/scripts/select-build-version.py'))
select = version['select_version']


class PlatformVersion(unittest.TestCase):
    def test_candidate_and_stable_share_calculated_base(self):
        for requested in ('', '1.2.0', '1.2.0-alpha.1', '1.2.0-beta.2'):
            self.assertEqual(select(requested, '1.2.0', '1.1.1', ''), requested or '1.2.0')
        with self.assertRaisesRegex(ValueError, 'match the calculated'):
            select('1.2.1', '1.2.0', '1.1.1', '')

    def test_build_uses_draft_aware_release_calculation(self):
        workflows = ROOT / '.github/workflows'
        prepare = (workflows / 'prepare-release.yml').read_text()
        build = (workflows / 'build-artifacts.yml').read_text()
        for name, output in [('previous-version', 'previous-version'), ('calculated-version', 'version')]:
            self.assertIn(name + ': ${{ steps.semantic.outputs.' + output, prepare)
            self.assertIn(name + ': ${{ needs.version.outputs.' + name + ' }}', prepare)
        self.assertIn("if: inputs.release-version == ''", build)
        self.assertIn('STABLE_BASELINE: ${{ inputs.previous-version || steps.semantic.outputs.previous-version }}', build)
        self.assertIn('CALCULATED_VERSION: ${{ inputs.calculated-version || steps.semantic.outputs.version }}', build)

        # Run the actual selector step with the beta baseline and the kernel floor correction.
        step = build.split('id: build-versions', 1)[1].split('run: |', 1)[1].split('\n  layers:', 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'outputs'
            env = dict(os.environ, GITHUB_OUTPUT=str(output), REQUESTED_VERSION='2.0.6',
                       CALCULATED_VERSION='2.0.6', STABLE_BASELINE='2.0.5', APPROVED_MAJOR='',
                       KERNEL_VERSION='2.0.0', COMPATIBILITY_VERSION='0.4.0')

            def run(**changes):
                return subprocess.run(['bash', '-ec', textwrap.dedent(step)], cwd=ROOT,
                                      env={**env, **changes}, text=True, capture_output=True)

            result = run()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(output.read_text().splitlines(),
                             ['platform=2.0.6', 'kernel=2.0.0', 'compatibility=0.4.0'])
            self.assertNotEqual(run(CALCULATED_VERSION='2.0.5').returncode, 0)
            self.assertNotEqual(run(STABLE_BASELINE='').returncode, 0)
            self.assertEqual(run(STABLE_BASELINE='initial', CALCULATED_VERSION='',
                                 REQUESTED_VERSION='0.1.0-alpha.1').returncode, 0)

    def test_major_requires_owner_selection_for_release(self):
        self.assertEqual(select('', '2.0.0', '1.9.2', ''), '1.9.2')
        for requested in ('2.0.0', '2.0.0-beta.2'):
            with self.assertRaisesRegex(ValueError, 'exact new major'):
                select(requested, '2.0.0', '1.9.2', '')
            self.assertEqual(select(requested, '2.0.0', '1.9.2', '2.0.0'), requested)
            self.assertEqual(select(requested, '2.0.0', '1.9.2', requested), requested)

    def test_release_can_start_with_owner_assigned_candidate(self):
        self.assertEqual(select('0.1.0-alpha.2', '', '', ''), '0.1.0-alpha.2')

    @isolated_git_environment()
    def test_component_bootstrap_and_stable_tag_are_independent(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ',
                K2_KERNEL_VERSION='', K2_INITIAL_KERNEL_VERSION='1.0.1',
                K2_COMPATIBILITY_VERSION='', K2_INITIAL_COMPATIBILITY_VERSION='0.1.0'):
            root = Path(directory)
            resolve = version['platform_version'].__globals__['component_version']
            self.assertEqual(resolve(root, 'kernel'), '1.0.1')
            self.assertEqual(resolve(root, 'compatibility'), '0.1.0')
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            subprocess.run(['git', '-c', 'user.email=test@example.invalid', '-c', 'user.name=Test',
                            'commit', '--allow-empty', '-qm', 'initial'], cwd=root, check=True)
            subprocess.run(['git', 'tag', 'kernel-v1.2.0'], cwd=root, check=True)
            self.assertEqual(resolve(root, 'kernel'), '1.2.0')
            self.assertEqual(resolve(root, 'compatibility'), '0.1.0')

    @isolated_git_environment()
    def test_source_export_requires_explicit_version_and_checkout_can_use_tag(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='', K2_INITIAL_PLATFORM_VERSION=''):
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, 'Set K2_PLATFORM_RELEASE_VERSION'):
                version['platform_version'](root)
            self.assertEqual(version['platform_version'](root, override='1.0.1-beta.1'), '1.0.1-beta.1')
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            subprocess.run(['git', '-c', 'user.email=test@example.invalid', '-c', 'user.name=Test',
                            'commit', '--allow-empty', '-qm', 'initial'], cwd=root, check=True)
            subprocess.run(['git', 'tag', 'v1.2.3-alpha.1'], cwd=root, check=True)
            self.assertEqual(version['platform_version'](root), '1.2.3-alpha.1')
