# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Developer snapshots read only the allowlisted, bounded inputs."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    'developer_evidence', ROOT / 'platform/diagnostics/collect-evidence.py')
evidence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evidence)


class DeveloperEvidence(unittest.TestCase):
    def test_snapshot_reports_unavailable_and_truncated_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            proc = root / 'proc'
            process = proc / '42'
            process.mkdir(parents=True)
            (process / 'status').write_text('Name:\tsyslogd\nUid:\t0\nGroups:\t0\n')
            (proc / 'meminfo').write_text('x' * (evidence.TEXT_LIMIT + 1))
            devices = root / 'sys/class/tty'
            devices.mkdir(parents=True)
            for index in range(evidence.DEVICE_LIMIT + 1):
                (devices / f'tty{index}').touch()
            result = evidence.collect(root)
        self.assertEqual(result['processes']['entries']['42']['text'], 'Name:\tsyslogd\nUid:\t0')
        self.assertTrue(result['proc']['meminfo']['truncated'])
        self.assertEqual(len(result['proc']['meminfo']['text']), evidence.TEXT_LIMIT)
        self.assertTrue(result['devices']['sys/class/tty']['truncated'])
        self.assertIn('errno', result['software_readbacks']['clocks'])
