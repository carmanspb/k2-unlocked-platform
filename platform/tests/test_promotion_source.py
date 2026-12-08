"""Verify promotion tree identity without requiring reverse history merges."""

from copy import deepcopy
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[2]
verify = runpy.run_path(str(ROOT / '.github/scripts/check-promotion-tree.py'))['verify']
REPOSITORY = 'carmanspb/k2-unlocked-platform'


class PromotionTree(unittest.TestCase):
    def setUp(self):
        self.event = {'pull_request': {'base': {'ref': 'main', 'sha': 'a' * 40},
                      'head': {'ref': 'develop', 'sha': 'b' * 40, 'repo': {'full_name': REPOSITORY}}}}
        self.commits = {'c' * 40: {'parents': [{'sha': 'a' * 40}, {'sha': 'b' * 40}],
                                 'tree': {'sha': 'd' * 40}},
                        'b' * 40: {'tree': {'sha': 'd' * 40}}}

    def request(self, repository, revision):
        self.assertEqual(repository, REPOSITORY)
        return self.commits[revision]

    def test_identical_merge_accepts_shared_history_without_reverse_merge(self):
        verify(self.event, REPOSITORY, 'c' * 40, self.request)

    def test_conflict_resolution_or_main_only_changes_are_rejected(self):
        self.commits['c' * 40]['tree']['sha'] = 'e' * 40
        with self.assertRaisesRegex(ValueError, 'complete verified develop tree'):
            verify(self.event, REPOSITORY, 'c' * 40, self.request)

    def test_wrong_source_fork_deleted_repo_or_base_are_rejected(self):
        for part, field, value in [('head', 'ref', 'feature'), ('head', 'repo', None),
                                    ('head', 'repo', {'full_name': 'fork/platform'}), ('base', 'ref', 'develop')]:
            event = deepcopy(self.event)
            event['pull_request'][part][field] = value
            with self.assertRaisesRegex(ValueError, 'Promote develop'):
                verify(event, REPOSITORY, 'c' * 40, self.request)

    def test_other_merge_commit_cannot_satisfy_this_head(self):
        self.commits['c' * 40]['parents'][1]['sha'] = 'e' * 40
        with self.assertRaisesRegex(ValueError, 'exact promotion PR'):
            verify(self.event, REPOSITORY, 'c' * 40, self.request)

    def test_octopus_squash_or_non_commit_inputs_are_rejected(self):
        for parents in ([], [{'sha': 'b' * 40}], [{'sha': 'a' * 40}] * 3):
            self.commits['c' * 40]['parents'] = parents
            with self.assertRaisesRegex(ValueError, 'two-parent'):
                verify(self.event, REPOSITORY, 'c' * 40, self.request)
        with self.assertRaisesRegex(ValueError, 'exact promotion commit SHA'):
            verify(self.event, REPOSITORY, 'main', self.request)
