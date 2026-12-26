#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Build the appended K2 Plus tree with K2 Pro and base K2 trees embedded."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile


def embed(dtc, plus, pro, output, base):
    command = [str(dtc), '-q', '-O', 'dtb']
    with tempfile.TemporaryDirectory(prefix='k2-device-trees-') as directory:
        scratch = Path(directory)
        pro_dtb = scratch / 'k2-pro.dtb'
        wrapper = scratch / 'shared.dts'
        subprocess.run(command + ['-I', 'dts', '-o', str(pro_dtb), str(pro)], check=True)
        base_dtb = scratch / 'k2.dtb'
        subprocess.run(command + ['-I', 'dts', '-o', str(base_dtb), str(base)], check=True)
        wrapper.write_text(
            f'/include/ {json.dumps(str(plus.resolve()))}\n'
            f'/ {{ creality,k2-dtb = /incbin/({json.dumps(str(base_dtb))}); }};\n'
            f'/ {{ creality,k2pro-dtb = /incbin/({json.dumps(str(pro_dtb))}); }};\n'
        )
        subprocess.run(command + ['-I', 'dts', '-o', str(output), str(wrapper)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('dtc', 'plus', 'pro', 'output', 'base'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    embed(args.dtc, args.plus, args.pro, args.output, args.base)


if __name__ == '__main__':
    main()
