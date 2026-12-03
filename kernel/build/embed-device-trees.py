#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Build the appended K2 Plus tree with a complete K2 Pro tree embedded."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile


def embed(dtc, plus, pro, output):
    command = [str(dtc), '-q', '-O', 'dtb']
    with tempfile.TemporaryDirectory(prefix='k2-device-trees-') as directory:
        scratch = Path(directory)
        pro_dtb = scratch / 'k2-pro.dtb'
        wrapper = scratch / 'shared.dts'
        subprocess.run(command + ['-I', 'dts', '-o', str(pro_dtb), str(pro)], check=True)
        wrapper.write_text(
            f'/include/ {json.dumps(str(plus.resolve()))}\n'
            f'/ {{ creality,k2pro-dtb = /incbin/({json.dumps(str(pro_dtb))}); }};\n'
        )
        subprocess.run(command + ['-I', 'dts', '-o', str(output), str(wrapper)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('dtc', 'plus', 'pro', 'output'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    embed(args.dtc, args.plus, args.pro, args.output)


if __name__ == '__main__':
    main()
