#!/usr/bin/env python3
"""Enforce the shared Python function-size and nesting limits."""
import argparse
import ast
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
MAX_LINES = 50
MAX_NESTING = 4
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPES = (*FUNCTIONS, ast.ClassDef)
BLOCKS = (ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Match)


def nesting(node, depth=0):
    if isinstance(node, SCOPES):
        return depth
    if isinstance(node, ast.If):
        branches = [nesting(child, depth + 1) for child in node.body]
        # A syntactic elif is a sibling branch, rather than a nested block.
        for child in node.orelse:
            level = depth if isinstance(child, ast.If) and child.col_offset == node.col_offset else depth + 1
            branches.append(nesting(child, level))
        return max([depth + 1, *branches])
    if isinstance(node, (ast.Try, ast.TryStar)):
        children = node.body + node.orelse + node.finalbody
        children += [child for handler in node.handlers for child in handler.body]
        return max([depth + 1, *(nesting(child, depth + 1) for child in children)])
    if isinstance(node, BLOCKS):
        depth += 1
    return max([depth, *(nesting(child, depth) for child in ast.iter_child_nodes(node))])


class FunctionVisitor(ast.NodeVisitor):
    def __init__(self):
        self.scope = []
        self.functions = []
        self.names = {}

    def visit_ClassDef(self, node):
        self.visit_scope(node)

    def visit_FunctionDef(self, node):
        name = '.'.join([*self.scope, node.name])
        number = self.names.get(name, 0) + 1
        self.names[name] = number
        if number > 1:
            name += f'#{number}'
        lines = node.end_lineno - node.lineno + 1
        depth = max([0, *(nesting(child) for child in node.body)])
        self.functions.append((name, node.lineno, lines, depth))
        self.visit_scope(node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_scope(self, node):
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()


def python_source(path):
    if path.suffix == '.py':
        return True
    if path.suffix:
        return False
    with path.open('rb') as stream:
        first = stream.readline(256)
    return first.startswith(b'#!') and b'python' in first


def tracked_python_files(root):
    paths = subprocess.check_output(['git', '-C', str(root), 'ls-files', '-z'])
    for entry in paths.decode().split('\0'):
        path = root / entry
        if entry and path.is_file() and not path.is_symlink() and python_source(path):
            yield path


def function_violations(lines, depth):
    metrics = {}
    if lines > MAX_LINES:
        metrics['lines'] = lines
    if depth > MAX_NESTING:
        metrics['nesting'] = depth
    return metrics


def scan(root):
    violations = []
    for path in tracked_python_files(root):
        visitor = FunctionVisitor()
        visitor.visit(ast.parse(path.read_bytes(), filename=str(path)))
        for name, line, lines, depth in visitor.functions:
            metrics = function_violations(lines, depth)
            if metrics:
                violations.append((path.relative_to(root), line, name, metrics))
    return violations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    violations = scan(ROOT)
    for path, line, name, metrics in violations:
        details = ', '.join(f'{metric}={value}' for metric, value in metrics.items())
        print(f'{path}:{line}: {name}: {details}')
    if violations:
        return 1
    print(f'Python maintainability: all functions within {MAX_LINES} lines and {MAX_NESTING} nesting levels')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
