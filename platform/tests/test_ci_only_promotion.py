"""Require actual develop qualification and exact CI-only file parity."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('promotion', ROOT / '.github/scripts/verify-ci-only-promotion.py')
promotion = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(promotion)


class CIOnlyPromotion(unittest.TestCase):
    def test_real_git_merge_parity_requires_actual_develop_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def git(*args):
                return subprocess.check_output(['git', '-c', 'user.name=CI', '-c', 'user.email=ci@example.invalid', *args], cwd=root).decode().strip()
            git('init', '-q', '-b', 'main')
            (root/'runtime').write_text('stable')
            (root/'workflow').write_text('old')
            git('add', '.'); git('commit', '-qm', 'stable')
            base = git('rev-parse', 'HEAD')
            git('switch', '-qc', 'develop')
            (root/'runtime').write_text('new runtime')
            (root/'workflow').write_text('reviewed CI')
            git('add', '.'); git('commit', '-qm', 'develop')
            develop = git('rev-parse', 'HEAD')
            git('switch', '-qc', 'repo/ci-only-fixture', base)
            (root/'workflow').write_text('reviewed CI')
            git('add', '.'); git('commit', '-qm', 'only CI')
            head = git('rev-parse', 'HEAD')
            git('switch', '-q', 'main'); git('merge', '--no-ff', '-qm', 'CI only', head)
            merge = git('rev-parse', 'HEAD')
            with patch.object(promotion, 'ROOT', root):
                self.assertEqual(promotion.prove_parity(base, head, merge, develop), ['workflow'])
                self.assertEqual((root/'runtime').read_text(), 'stable')
                with self.assertRaisesRegex(ValueError, 'not identical'):
                    promotion.prove_parity(base, head, merge, base)
                with self.assertRaisesRegex(ValueError, 'exact PR merge'):
                    promotion.prove_parity(base, develop, merge, develop)

    def test_no_exact_successful_develop_status_rejects(self):
        with patch.object(promotion, 'api', return_value={'statuses':[{'context':promotion.CONTEXT,'state':'pending'}]}):
            with self.assertRaisesRegex(ValueError, 'not succeeded'):
                promotion.develop_artifact('a'*40)

    def test_wrong_artifact_and_missing_receipt_are_not_accepted(self):
        run = {'head_sha':'a'*40, 'head_branch':'develop', 'status':'completed', 'conclusion':'success',
               'path':'.github/workflows/develop-build.yml'}
        status = {'statuses':[{'context':promotion.CONTEXT, 'state':'success',
                              'target_url':f'https://github.com/{promotion.REPO}/actions/runs/20'}]}
        artifact = {'name':'confirmed-hardware-qualification','expired':False,'id':12,
                    'workflow_run':{'id':20,'head_sha':'b'*40},'digest':'sha256:'+'c'*64}
        for artifacts in ([], [artifact]):
            with patch.object(promotion, 'api', side_effect=[status,run,{'artifacts':artifacts}]):
                with self.assertRaises(ValueError):
                    promotion.develop_artifact('a'*40)

    def test_ci_only_requires_all_independent_gates_before_status(self):
        workflow = (ROOT/'.github/workflows/verify.yml').read_text()
        self.assertIn('release-branch-policy@main',workflow)
        self.assertIn('needs: [host, kernel-inputs]',workflow)
        self.assertIn('"$CI_ONLY_RESULT" == success',workflow)
        self.assertIn("needs.verify.result == 'success' && needs.ci-only-proof.result == 'success'",workflow)
        self.assertIn('CI-only main tree verified; exact develop artifact passed hardware fixtures',workflow)


if __name__ == '__main__':
    unittest.main()
