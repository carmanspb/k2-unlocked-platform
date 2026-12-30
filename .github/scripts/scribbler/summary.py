"""Combine the kernel audit's independent ARM jobs without hiding empty results."""
from collections import Counter
import json
import os
from pathlib import Path
import re


def panel_report(root, folder, title, model):
    """Require each actual panel target and the exact built image identity."""
    panel = json.loads((root / folder / 'result.json').read_text())
    digest = panel['image_sha256']
    if not re.fullmatch('[a-f0-9]{64}', digest):
        raise ValueError('invalid image hash')
    revision = (root / folder / "scribbler-revision.txt").read_text().strip()
    if not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("invalid Scribbler revision")
    targets = panel['targets']
    expected = [[60, 60], [419, 60], [240, 400], [60, 739], [419, 739]]
    if (not isinstance(targets, list) or [t['xy'] for t in targets] != expected
        or panel['visible_targets'] != 5 or panel['goodix_events'] != 5
        or panel['panel_states'] != ['ready']
        or panel['boot_model'] != [model]
        or panel['panel_driver_enabled'] is not True or panel['kernel_errors']
        or not all(target_passed(t) for t in targets)):
        raise ValueError('incomplete panel or touch evidence')
    return digest, revision, (f'### {title} behavior\n\n'
                    f'Image SHA-256 `{digest}`, Scribbler `{revision}`. All five rendered targets were visible '
                    'in the emulated panel and received matching Linux Goodix events. '
                    'The frozen stock-derived model is limited to this board and panel; '
                    'Wi-Fi registration and physical optical output are not tested.')


def target_passed(target):
    red, green, blue = target['pixel']
    outside = target['outside']
    return (target['visible'] is True and target['goodix_event'] is True
            and target['panel_state'] == 'ready' and green > 20
            and green > 2 * max(red, blue) and len(outside) == 3 and max(outside) < 10)


def add_optical_reports(root, sections, counts, hashes, errors):
    revisions = set()
    for folder, title, model in (('panel-contract', 'F012 TJC panel and Goodix', 'Creality K2 Pro'),
                                 ('plus-panel-contract', 'F008 GC9503 panel and Goodix', 'Creality K2 Plus')):
        try:
            digest, revision, prose = panel_report(root, folder, title, model)
            hashes.add(digest)
            revisions.add(revision)
            counts.append(f'| {title} | 1 | 0 | 0 | 🟢 Passed |')
            sections.append(prose)
        except (OSError, KeyError, TypeError, ValueError):
            errors.append(f'Missing, invalid or failed {title} evidence')
            counts.append(f'| {title} | — | — | — | 🔴 Incomplete or failed |')
    if len(revisions) > 1:
        errors.append('The optical fixtures used different Scribbler revisions')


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
    add_optical_reports(root, sections, counts, hashes, errors)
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
