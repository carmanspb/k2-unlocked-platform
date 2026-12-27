#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Refresh the offline launcher from the packaged stock inventory source."""
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GATES = '# BEGIN GENERATED TRIAL CHECKS (shared/baseline.py)'
START = '# BEGIN GENERATED INVENTORY (shared/baseline.py)'
END = '# END GENERATED INVENTORY'


def embedded(source):
    # The distribution installer imports only the read-only inventory block.
    gates = source[source.index('MINIMUM_STOCK_VERSION ='):source.index('class Stock:')]
    stock = source[source.index('class Stock:'):source.index('    def sha256(self')]
    report = source[source.index('def support_value('):source.index('def wireless_status(')]
    return GATES + '\n' + gates + START + '\n' + stock.rstrip() + '\n\n\n' + report.rstrip() + '\n' + END


def sync(check):
    target = ROOT / 'compatibility-check/installer/install.py'
    source = target.read_text()
    before, after = source.split(GATES)
    _, after = after.split(END)
    updated = before + embedded((ROOT / 'shared/baseline.py').read_text()) + after
    if source != updated:
        if check:
            raise SystemExit('Stale stock inventory. Run python3 shared/sync_inventory.py')
        target.write_text(updated)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    sync(parser.parse_args().check)
