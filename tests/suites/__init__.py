# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Discover the component suites from the repository's test entry point."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]


def load_tests(loader, tests, pattern):
    suites = [ROOT / component / 'tests' for component in
              ('kernel', 'compatibility-check', 'platform')]
    sys.path.extend(str(suite) for suite in suites if str(suite) not in sys.path)
    return unittest.TestSuite(
        unittest.TestLoader().discover(str(suite), pattern=pattern or 'test*.py',
                                       top_level_dir=str(suite))
        for suite in suites
    )
