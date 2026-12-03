#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check the processed EMAC clock contract without changing other variants."""
import argparse
import json
from pathlib import Path

import jsonschema


def check(path):
    processed = json.loads(path.read_text())
    binding = processed['http://devicetree.org/schemas/net/allwinner,sun8i-a83t-emac.yaml']
    # Test the changed clock rules independently of unrelated MAC/PHY properties.
    schema = {
        'properties': {key: binding['properties'][key]
                       for key in ('compatible', 'clocks', 'clock-names')},
        'allOf': [rule for rule in binding['allOf'] if '$ref' not in rule],
    }
    validator = jsonschema.Draft7Validator(schema)
    d1 = ['allwinner,sun20i-d1-emac', 'allwinner,sun50i-a64-emac']
    a64 = ['allwinner,sun50i-a64-emac']
    a523 = ['allwinner,sun55i-a523-gmac200', 'snps,dwmac-4.20a']
    cases = [
        ('D1 without optional reference', d1, ['stmmaceth'], True),
        ('D1 external PHY reference', d1, ['stmmaceth', 'ephy'], True),
        ('D1 wrong extra clock', d1, ['stmmaceth', 'mbus'], False),
        ('D1 wrong primary clock', d1, ['ephy'], False),
        ('A64 unchanged', a64, ['stmmaceth'], True),
        ('A64 extra clock refused', a64, ['stmmaceth', 'ephy'], False),
        ('A523 MBUS unchanged', a523, ['stmmaceth', 'mbus'], True),
        ('A523 wrong extra clock', a523, ['stmmaceth', 'ephy'], False),
        ('A523 missing MBUS', a523, ['stmmaceth'], False),
    ]
    for name, compatible, clocks, expected in cases:
        node = {'compatible': compatible, 'clock-names': clocks,
                'clocks': [[1, index] for index in range(len(clocks))]}
        if compatible == a523:
            node['power-domains'] = [[1]]
        errors = list(validator.iter_errors(node))
        if (not errors) != expected:
            raise ValueError(f'{name}: unexpected validation result: '
                             + '; '.join(error.message for error in errors))
        print(f'{name}: {"accepted" if not errors else "rejected"}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--schema', type=Path, required=True,
                        help='JSON output of dt-mk-schema for the patched binding')
    check(parser.parse_args().schema)
