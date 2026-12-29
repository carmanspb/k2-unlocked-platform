"""Combine the kernel audit's independent ARM jobs without hiding empty results."""
from collections import Counter
import json
import os
from pathlib import Path
import re


def combine(root, version, jobs):
    sections, counts, hashes, errors = [], [], set(), []
    for title, data, prose in [('Boot and cameras', 'results.json', 'summary.md'),
                               ('Peripherals', 'hardware/hardware.json', 'hardware/hardware.md')]:
        try:
            record = json.loads((root / data).read_text())
            digest = record['sha256']
            statuses = Counter(row['status'] for row in record['cases'])
            if not statuses or statuses.keys() - {'PASS', 'WARN', 'FAIL'}:
                raise ValueError('invalid cases')
            if not re.fullmatch('[a-f0-9]{64}', digest):
                raise ValueError('invalid SHA-256')
            hashes.add(digest)
            sections.append((root / prose).read_text().strip())
            if not sections[-1]:
                raise ValueError('empty summary')
        except (OSError, KeyError, TypeError, ValueError):
            errors.append('Missing or invalid results for ' + title.lower())
            counts.append(f'| {title} | — | — | — | 🔴 Incomplete |')
            continue
        if statuses['FAIL']:
            errors.append(f"{title} recorded {statuses['FAIL']} failures")
        icon = '🔴 Failed' if statuses['FAIL'] else ('🟡 Startup flag' if statuses['WARN'] else '🟢 Passed')
        counts.append(f"| {title} | {statuses['PASS']} | {statuses['WARN']} | {statuses['FAIL']} | {icon} |")
        if title == 'Boot and cameras':
            sections.append('\n'.join(['### Individual boot and stream results', '',
                '| Model | Panel | USB path | Transfer | Result |', '|---|---|---|---|---|'] +
                [f"| {'Base K2' if r['model'] == 'K2' else 'K2 ' + r['model']} | {r['panel']} | {r['host']} | {r['mode']} | {r['status']} |"
                 for r in record['cases']]))
    if len(hashes) > 1:
        errors.append('The jobs used different kernel images')
    if jobs != 'success':
        errors.append('A build or probe job did not finish successfully. Check the job logs.')
    heading = '🔴 Needs attention' if errors else 'Completed'
    report = ['# Kernel compatibility in Scribbler', '', f'**{heading}** · Kernel `{version}`', '',
              'These checks exercise emulated hardware. Physical operation still requires a printer.', '',
              '| Checks | Clean | Startup flag then clean | Failed | Result |', '|---|---|---|---|---|',
              *counts, '', *['- ' + issue for issue in errors], '', *sections]
    return '\n'.join(report) + '\n', not errors


if __name__ == '__main__':
    root = Path('results')
    root.mkdir(exist_ok=True)
    text, passed = combine(root, os.environ['VERSION'], os.environ['PROBES'])
    (root / 'kernel-validation.md').write_text(text)
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as stream:
        stream.write(text)
    raise SystemExit(0 if passed else 1)
