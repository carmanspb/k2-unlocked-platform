# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Stage updates redraw only the loading screen, using fixed non-private labels."""
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class ScreenStatus(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        for name in ('bin', 'private', 'etc'):
            (self.folder / name).mkdir()
        (self.folder / 'private/storage-ready').write_text('protected\n')
        (self.folder / 'etc/peripheral-batch').write_text('guarded-peripheral-batch-v1\n')
        (self.folder / 'mounts').write_text('/dev/fixture / squashfs ro 0 0\n')
        (self.folder / 'framebuffer').touch()
        for name, body in [('uname', 'echo 6.18.66-k2-unlocked-minimal'), ('id', 'echo 0'),
                           ('peripherals', 'echo "$1" >>' + shlex.quote(str(self.folder / 'draws')))]:
            p = self.folder / 'bin' / name
            p.write_text('#!/bin/sh\n' + body + '\n')
            p.chmod(0o700)
        source = (ROOT / 'compatibility-check/runtime/minimal-linux/screen-status').read_text()
        source = source.replace('export PATH=/usr/sbin:/usr/bin:/sbin:/bin',
                                'export PATH=' + str(self.folder / 'bin') + ':/usr/bin:/bin')
        source = source.replace('-c /dev/fb0', '-f ' + str(self.folder / 'framebuffer'))
        for original, replacement in (('/run/private', self.folder / 'private'),
                                      ('/etc/k2-unlocked', self.folder / 'etc'),
                                      ('/proc/mounts', self.folder / 'mounts'),
                                      ('/usr/sbin/k2-peripherals', self.folder / 'bin/peripherals')):
            source = source.replace(original, str(replacement))
        self.script = self.folder / 'status'
        self.script.write_text(source)

    def run_stage(self, stage):
        return subprocess.run(['/bin/sh', str(self.script), stage], capture_output=True, timeout=5)

    def test_stages_redraw_loading_screen_without_exposing_arbitrary_text(self):
        for stage in ('wifi', 'camera', 'checking', 'internet', 'display', 'saving', 'returning', 'ready', 'failed'):
            self.assertEqual(self.run_stage(stage).returncode, 0)
            self.assertEqual((self.folder / 'private/screen-stage').read_text(), stage + '\n')
        self.assertEqual((self.folder / 'draws').read_text().splitlines(), ['--splash'] * 9)
        self.assertEqual(self.run_stage('SSID or account information').returncode, 64)
        self.assertEqual((self.folder / 'private/screen-stage').read_text(), 'failed\n')
        self.assertFalse(list((self.folder / 'private').glob('.screen-stage.*')))

    def test_colour_and_target_sequence_is_not_overpainted(self):
        active = self.folder / 'private/screen-test-active'
        active.touch()
        self.assertEqual(self.run_stage('wifi').returncode, 0)
        self.assertEqual((self.folder / 'private/screen-stage').read_text(), 'wifi\n')
        self.assertFalse((self.folder / 'draws').exists())
        active.unlink()
        self.assertEqual(self.run_stage('saving').returncode, 0)
        self.assertEqual((self.folder / 'draws').read_text(), '--splash\n')

    def test_early_stage_is_saved_before_display_registration(self):
        (self.folder / 'framebuffer').unlink()
        self.assertEqual(self.run_stage('wifi').returncode, 0)
        self.assertEqual((self.folder / 'private/screen-stage').read_text(), 'wifi\n')
        self.assertFalse((self.folder / 'draws').exists())

    def test_unprotected_root_cannot_update_or_draw(self):
        (self.folder / 'mounts').write_text('/dev/fixture / squashfs rw 0 0\n')
        self.assertNotEqual(self.run_stage('wifi').returncode, 0)
        self.assertFalse((self.folder / 'private/screen-stage').exists())
        self.assertFalse((self.folder / 'draws').exists())
