# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check command boundaries for the disposable compiler root."""
from argparse import Namespace
from pathlib import Path
import runpy
import unittest


BUILDER = Path(__file__).resolve().parents[1] / 'build/build-component-wheels.py'


class WheelGuest(unittest.TestCase):
    def command(self, bwrap, **options):
        args = Namespace(bwrap=bwrap, proot=Path('/tools/proot'), qemu=Path('/tools/qemu-arm'))
        return runpy.run_path(str(BUILDER))['wheel_guest'](args, '/rootfs', '/inputs', '/output', **options)

    def test_isolated_build_keeps_sources_read_only_and_output_writable(self):
        cmd = self.command(Path('/tools/bwrap'))
        self.assertEqual(cmd[0], '/tools/bwrap')
        self.assertNotIn('/tools/proot', cmd)
        self.assertIn('--unshare-all', cmd)
        self.assertIn('--clearenv', cmd)
        self.assertEqual(cmd[cmd.index('/inputs') - 1:cmd.index('/inputs') + 2],
                         ['--ro-bind', '/inputs', '/build-inputs'])
        self.assertEqual(cmd[cmd.index('/output') - 1:cmd.index('/output') + 2],
                         ['--bind', '/output', '/built-wheels'])
        self.assertEqual(cmd[-1], '--')

    def test_only_the_compiler_mounts_proc_to_keep_apk_hooks_file_backed(self):
        tool = Path('/tools/bwrap')
        self.assertNotIn('--proc', self.command(tool, installing=True))
        self.assertIn('--proc', self.command(tool))

    def test_local_builder_retains_explicit_qemu_without_binfmt(self):
        cmd = self.command(None)
        self.assertEqual(cmd[:6], ['/tools/proot', '-0', '-r', '/rootfs', '-q', '/tools/qemu-arm'])
        self.assertIn('/inputs:/build-inputs', cmd)
        self.assertIn('/output:/built-wheels', cmd)
