"""Verify the source receipt is separate from immutable public Platform assets."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('candidate', ROOT / '.github/scripts/prepare-platform-candidate-source.py')
candidate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(candidate)


class CandidateSource(unittest.TestCase):
    def test_source_receipt_rejects_wrong_selected_commit_run_or_channel(self):
        env = dict(GITHUB_REPOSITORY='carmanspb/k2-unlocked-platform', GITHUB_RUN_ID='5',
                   GITHUB_SHA='a'*40, GITHUB_REF='refs/heads/main')
        for channel in ('stable', 'alpha', 'beta'):
            selected = 'a'*40 if channel == 'stable' else 'b'*40
            canonical = 'c'*40 if channel == 'stable' else selected
            record = dict(schema_version=1, repository=env['GITHUB_REPOSITORY'], run_id=5,
                          channel=channel, source_branch='main' if channel == 'stable' else 'develop',
                          source_commit=canonical, selected_source_commit=selected,
                          workflow_commit=env['GITHUB_SHA'], workflow_ref='main')
            with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env), patch.object(candidate, 'git', return_value=selected):
                path = Path(tmp) / candidate.RECEIPT
                path.write_text(json.dumps(record))
                self.assertEqual(candidate.receipt(path, canonical, selected, channel), record)
                for changed in (dict(record, run_id=6), dict(record, source_branch='bogus'),
                                dict(record, selected_source_commit='d'*40), dict(record, workflow_ref='develop')):
                    path.write_text(json.dumps(changed))
                    with self.assertRaises(ValueError):
                        candidate.receipt(path, canonical, selected, channel)

    def test_canonical_tools_are_verified_before_manifest_relabel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools = root / 'platform-tools.tar'
            tools.write_bytes(b'selected archive')
            other = root / 'kernel-bundle.tar'
            other.write_bytes(b'qualified kernel')
            source = dict(source_commit='a'*40, selected_source_commit='b'*40)
            manifest = root / candidate.MANIFEST
            manifest.write_text(json.dumps(dict(source_revision='b'*40, files={tools.name:candidate.sha256(tools), other.name:candidate.sha256(other)})))
            with patch.object(candidate, 'git', return_value='platform/update/changed'):
                with self.assertRaisesRegex(ValueError, 'tooling differ'):
                    candidate.canonicalize(root, source)
            with patch.object(candidate, 'git', return_value=''), patch.object(candidate.runpy, 'run_path', return_value={
                    'archive_distribution_tools': lambda path, revision: path.write_bytes(revision.encode())}):
                result = candidate.canonicalize(root, source)
            self.assertEqual(result['source_revision'], source['source_commit'])
            self.assertEqual(tools.read_bytes(), b'a'*40)
            self.assertEqual(result['files'][tools.name], candidate.sha256(tools))
            self.assertEqual(other.read_bytes(), b'qualified kernel')
            self.assertEqual(result['files'][other.name], candidate.sha256(other))
            receipt = root / 'receipt-checkpoint.json'
            receipt.write_text(json.dumps(source))
            candidate.attach(root, receipt, source)
            self.assertEqual((root / candidate.RECEIPT).read_bytes(), receipt.read_bytes())
            with self.assertRaises(ValueError):
                candidate.attach(root, receipt, source)

    def test_reuse_preserves_manifest_and_payload_without_rearchiving(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = dict(source_commit='a'*40, selected_source_commit='b'*40)
            manifest = root / candidate.MANIFEST
            data = b'{"source_revision":"' + b'a'*40 + b'"}\n'
            manifest.write_bytes(data)
            with patch.object(candidate, 'git', side_effect=AssertionError('No changes')):
                candidate.canonicalize(root, source, reused=True)
            self.assertEqual(manifest.read_bytes(), data)

    def test_receipt_attached_after_retain_and_qualified_bytes_gate(self):
        workflow = (ROOT / '.github/workflows/build-artifacts.yml').read_text()
        self.assertLess(workflow.index(' verify-packaged '), workflow.index(' canonicalize '))
        self.assertLess(workflow.index(' canonicalize '), workflow.index('verify-retained-platform-assets.py'))
        self.assertLess(workflow.index('verify-retained-platform-assets.py'), workflow.index(' attach '))
        self.assertLess(workflow.index(' attach '), workflow.index('name: platform-release-assets'))
        prepare = (ROOT / '.github/workflows/prepare-release.yml').read_text()
        self.assertIn('RELEASE_SHA: ${{ steps.source.outputs.release-sha }}', prepare)
        self.assertIn('git checkout --detach "$RELEASE_SHA"', prepare)
        self.assertIn('uses: ./.release-tools/.github/actions/release-source', prepare)
        self.assertIn('uses: ./.release-tools/.github/actions/release-channel', prepare)
        self.assertIn('source-sha: ${{ needs.version.outputs.source-sha }}', prepare)
        self.assertIn('source-artifact-id: ${{ steps.source.outputs.source-artifact-id }}', prepare)
        self.assertIn('artifact-ids: ${{ needs.version.outputs.source-artifact-id }}', prepare)


if __name__ == '__main__':
    unittest.main()
