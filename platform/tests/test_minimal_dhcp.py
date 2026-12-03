# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Run the DHCP hook against disposable paths and inert network commands."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class DhcpHook(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.calls = self.root / 'calls'
        for name, body in {
            'uname': 'echo 6.18.66-k2-unlocked-minimal',
            'id': 'echo 0',
            'ifconfig': 'echo ifconfig "$@" >>"$CALLS"',
            'route': 'echo route "$@" >>"$CALLS"',
        }.items():
            p = self.bin / name
            p.write_text('#!/bin/sh\n' + body + '\n')
            p.chmod(0o700)
        for name in ('run/private', 'run/log', 'etc', 'tmp'):
            (self.root / name).mkdir(parents=True)
        (self.root / 'run/private/storage-ready').write_text('protected\n')
        (self.root / 'etc/resolv.conf').symlink_to('../tmp/resolv.conf')
        source = (ROOT / 'compatibility-check/runtime/minimal-linux/dhcp').read_text()
        source = source.replace('export PATH=/usr/sbin:/usr/bin:/sbin:/bin',
                                'export PATH=' + str(self.bin) + ':/usr/bin:/bin')
        source = re.sub(r'/run/private|/run/log|/etc/resolv.conf|(?<!\.)/tmp/resolv.conf',
                        lambda match: str(self.root) + match.group(), source)
        source = source.replace('../tmp/resolv.conf|' + str(self.root) + '/tmp/resolv.conf)',
                                '../tmp/resolv.conf|/tmp/resolv.conf)')
        self.script = self.root / 'dhcp'
        self.script.write_text(source)

    def run_hook(self, **changes):
        env = dict(os.environ, CALLS=str(self.calls), interface='wlan0',
                   ip='192.0.2.2', subnet='255.255.255.0', router='192.0.2.1', dns='192.0.2.1')
        env.update(changes)
        return subprocess.run(['sh', str(self.script), 'bound'], env=env,
                              capture_output=True, timeout=5)

    def test_bound_configures_only_trial_wlan_and_private_resolver(self):
        result = self.run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'tmp/resolv.conf').read_text(), 'nameserver 192.0.2.1\n')
        self.assertEqual((self.root / 'tmp/resolv.conf').stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.root / 'run/private/dhcp-ready').read_text(), 'qualified\n')
        self.assertEqual((self.root / 'run/log/startup.log').read_text(),
                         'minimal-linux-ipv4-address-192.0.2.2\n')
        self.assertIn('ifconfig wlan0 192.0.2.2 netmask 255.255.255.0 up', self.calls.read_text())

    def test_invalid_input_never_reaches_network_commands(self):
        for changes in ({'interface': 'eth0'}, {'ip': '999.0.0.1'},
                        {'router': '192.0.2.1;touch'}, {'dns': '$(touch /bad)'},
                        {'dns': '192.0.2.1 ' * 4}):
            with self.subTest(changes=changes):
                self.assertNotEqual(self.run_hook(**changes).returncode, 0)
                self.assertFalse(self.calls.exists())
                self.assertFalse((self.root / 'tmp/resolv.conf').exists())
                self.assertFalse((self.root / 'run/log/startup.log').exists())

    def test_unprotected_storage_refuses_configuration(self):
        (self.root / 'run/private/storage-ready').write_text('unprotected\n')
        self.assertNotEqual(self.run_hook().returncode, 0)
        self.assertFalse(self.calls.exists())

    def test_resolver_symlink_cannot_escape_ram_fixture(self):
        outside = self.root / 'preserved'
        outside.write_text('unchanged')
        (self.root / 'tmp/resolv.conf').symlink_to(outside)
        self.assertNotEqual(self.run_hook().returncode, 0)
        self.assertFalse(self.calls.exists())
        self.assertEqual(outside.read_text(), 'unchanged')
