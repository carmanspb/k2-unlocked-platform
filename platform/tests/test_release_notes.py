# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Verify that Platform release drafts use the shared Services notes format."""
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[2]
RENDER = runpy.run_path(str(ROOT / '.github/scripts/render-release-notes.py'))['render']
TEMPLATE = (ROOT / '.github/release-notes-template.md').read_text()


class ReleaseNotes(unittest.TestCase):
    def test_renders_shared_categories_and_omits_internal_entries(self):
        generated = '''## ✨ New Features
* Added firmware trials by @owner in https://github.com/carmanspb/k2-unlocked-platform/pull/36

## Other Changes
* Internal maintenance

**Full Changelog**: https://github.com/carmanspb/k2-unlocked-platform/compare/v0.1.0-alpha.1...v0.1.0-alpha.2
'''
        notes = RENDER(TEMPLATE, generated, 'A simpler firmware trial.')
        self.assertIn('## Highlights\n\nA simpler firmware trial.', notes)
        self.assertIn('## ✨ New Features\n\n* Added firmware trials', notes)
        self.assertIn('**Full Changelog**:', notes)
        self.assertNotIn('@owner', notes)
        self.assertNotIn('Internal maintenance', notes)
        self.assertNotIn('Breaking Changes', notes)

    def test_refuses_notes_without_comparison(self):
        with self.assertRaisesRegex(ValueError, 'full changelog link'):
            RENDER(TEMPLATE, '## ✨ New Features\n* Feature')
