# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Console output for the compatibility check stages."""
START_STAGES = {
    'verify': 'Verifying the compatibility bundle…',
    'backup': 'Backing up and verifying the test slot…',
    'stage': 'Staging and verifying the test files…',
    'boot': 'Checking boot settings before requesting one test boot…',
}
REPORT_STAGES = {
    'verify': 'Verifying the compatibility bundle for the report…',
    'recover': 'Completing test slot recovery…',
    'archive': 'Writing and checking the compatibility results ZIP…',
}
KEEP_STAGED_REPORT_STAGES = {
    **REPORT_STAGES,
    'recover': 'Clearing the temporary handler and leaving the test slot staged…',
}


def notice(message):
    # Losing the output stream must not interrupt a storage operation.
    try:
        print(message, flush=True)
    except OSError:
        pass


def announce(stages, stage, output=notice):
    if output is not None:
        number = tuple(stages).index(stage) + 1
        output(f'[{number}/{len(stages)}] {stages[stage]}')
