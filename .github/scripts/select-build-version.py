# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Select a Platform build version from the shared calculator and release inputs."""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'shared'))
from build_identity import checked_version, platform_version


def select_version(requested, calculated, baseline, approved_major):
    if not baseline:
        return checked_version(requested) if requested else platform_version(ROOT)
    current = checked_version(baseline)
    next_version = checked_version(calculated)
    version = checked_version(requested) if requested else next_version
    base = version.split('-')[0]
    previous_major = int(current.split('.')[0])
    major = int(base.split('.')[0])
    if major > previous_major:
        if not requested:
            return current  # Continue CI at the last stable identity until the owner selects a major.
        if approved_major not in (base, version) or base != f'{major}.0.0':
            raise ValueError('Select the exact new major version before building a major release')
    elif base != next_version:
        raise ValueError(f'Requested Platform base must match the calculated {next_version}')
    return version


if __name__ == '__main__':
    try:
        print(select_version(*(os.environ.get(key, '') for key in
                               ('REQUESTED_VERSION', 'CALCULATED_VERSION', 'STABLE_BASELINE', 'APPROVED_MAJOR'))))
    except ValueError as error:
        sys.exit(str(error))
