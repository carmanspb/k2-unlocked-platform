# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Run base startup in a disposable tree with inert hardware/network commands."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class BaseStartup(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        tools = self.root / 'bin'
        tools.mkdir()
        for name in ('proc', 'sys', 'dev', 'run', 'tmp', 'etc'):
            (self.root / name).mkdir()
        (self.root / 'proc/mounts').write_text('')
        self.calls = self.root / 'calls'
        for name, body in {
            'uname': 'echo 6.18.66-k2-unlocked-minimal',
            'id': 'echo 0',
            'mount': ':',
            'ifconfig': '''[ "$1" = lo ] || exit 1
grep -q minimal-linux-base-ready "$STARTUP_LOG" && exit 1
printf '%s\n' "$*" >>"$CALLS"
exit "${LOOPBACK_EXIT:-0}"''',
        }.items():
            path = tools / name
            path.write_text('#!/bin/sh\n' + body + '\n')
            path.chmod(0o700)
        source = (ROOT / 'platform/rootfs/profiles/kernel-test/overlay/usr/sbin/k2-minimal-init').read_text()
        source = re.sub(r'/usr/sbin/k2-minimal-[a-z-]+|/proc|/sys|/dev|/run|/tmp|/etc',
                        lambda match: str(self.root) + match.group(), source)
        source = source.replace('export PATH=/usr/sbin:/usr/bin:/sbin:/bin',
                                'export PATH=' + str(tools) + ':/usr/bin:/bin')
        self.script = self.root / 'startup'
        self.script.write_text(source)

    def start(self, **environment):
        return subprocess.run(['sh', str(self.script)], capture_output=True, timeout=5,
            env=dict(os.environ, CALLS=str(self.calls),
                     STARTUP_LOG=str(self.root / 'run/log/startup.log'), **environment))

    def test_loopback_is_configured_before_base_ready(self):
        result = self.start()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.calls.exists(), 'Base startup never configured loopback')
        self.assertIn('lo 127.0.0.1 netmask 255.0.0.0 up', self.calls.read_text())
        self.assertIn('minimal-linux-base-ready', (self.root / 'run/log/startup.log').read_text())

    def test_loopback_failure_cannot_become_a_ready_base(self):
        self.assertNotEqual(self.start(LOOPBACK_EXIT='1').returncode, 0)
        self.assertNotIn('minimal-linux-base-ready', (self.root / 'run/log/startup.log').read_text())
