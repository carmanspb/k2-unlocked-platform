# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Verify the maintainability checks against representative AST shapes."""
import ast
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[2]
CHECK = runpy.run_path(str(ROOT / '.github/scripts/check-code-quality.py'))


def metrics(source):
    visitor = CHECK['FunctionVisitor']()
    visitor.visit(ast.parse(source))
    return {name: (lines, depth) for name, _, lines, depth in visitor.functions}


class CodeQuality(unittest.TestCase):
    def test_elif_and_except_do_not_add_a_level(self):
        result = metrics('''
def run():
    try:
        if ready:
            while waiting:
                pass
        elif stopped:
            with resource:
                pass
    except Exception:
        if failed:
            pass
''')
        self.assertEqual(result['run'], (11, 3))

    def test_nested_else_if_counts_as_a_nested_block(self):
        result = metrics('''
def run():
    if ready:
        pass
    else:
        if stopped:
            pass
''')
        self.assertEqual(result['run'], (6, 2))

    def test_nested_functions_have_independent_depth(self):
        result = metrics('''
class Example:
    def outer(self):
        if ready:
            def inner():
                for value in values:
                    if value:
                        pass
''')
        self.assertEqual(result, {'Example.outer': (6, 1), 'Example.outer.inner': (4, 2)})

    def test_function_limit_boundaries(self):
        check = CHECK['function_violations']
        for lines, depth, expected in (
                (50, 4, {}), (51, 4, {'lines': 51}),
                (50, 5, {'nesting': 5}), (51, 5, {'lines': 51, 'nesting': 5})):
            with self.subTest(lines=lines, depth=depth):
                self.assertEqual(check(lines, depth), expected)

    def test_nested_async_function_is_checked(self):
        result = metrics("""
async def outer():
    async with resource:
        async for item in values:
            while active:
                if ready:
                    for value in item:
                        pass
""")
        self.assertEqual(result['outer'], (7, 5))
        self.assertEqual(CHECK['function_violations'](*result['outer']), {'nesting': 5})
