#!/usr/bin/env python3
"""Reject development-only content in exported runtime filesystem archives."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'build/support'))
from runtime_contents import validate_runtime_archive


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archives', type=Path, nargs='+')
    args = parser.parse_args()
    for archive in args.archives:
        validate_runtime_archive(archive)
        print(f'Runtime content policy passed: {archive}')


if __name__ == '__main__':
    main()
