"""Test the startup gate without starting services or changing interfaces."""
import importlib.util
import io
import tarfile
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('network_startup_layout', ROOT / 'platform/build/support/linux_layout.py')
layout = importlib.util.module_from_spec(spec)
spec.loader.exec_module(layout)


class NetworkStartup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        service = self.root / 'etc/init.d/networking'
        service.parent.mkdir(parents=True)
        service.write_text('start() { :; }\n')
        layout.configure_network_readiness(self.root)
        self.guard = self.root / 'usr/libexec/k2-unlocked/network-ready'
        self.profile = self.root / 'interfaces'
        self.profile.write_text('auto lo\niface lo inet loopback\n')
        self.events = self.root / 'events'
        scripts = {
            'stat': 'printf "%s\\n" "$OWNER_MODE"',
            'rc-service': 'printf "%s\\n" "$*" >> "$EVENTS"; [ "$PREPARED" = yes ]',
            'ifquery': 'printf "parse\\n" >> "$EVENTS"; [ "$PARSE_OK" = yes ] || exit 1; printf "%s" "$INTERFACES"',
        }
        source = self.guard.read_text()
        for name, body in scripts.items():
            path = self.root / name
            path.write_text('#!/bin/sh\n'+body+'\n')
            path.chmod(0o755)
            original = '/bin/busybox stat' if name == 'stat' else '/sbin/'+name
            source = source.replace(original, str(path))
        self.guard.write_text(source)

    def run_guard(self, **overrides):
        env = dict(os.environ, OWNER_MODE='0:644', PREPARED='yes', PARSE_OK='yes',
                   INTERFACES='lo\n', EVENTS=str(self.events))
        env.update(overrides)
        return subprocess.run(['sh', str(self.guard), str(self.profile)],
                              env=env, capture_output=True, text=True, timeout=3)

    def test_prepared_wifi_ethernet_and_combined_profiles_pass(self):
        for interfaces in ('lo\nwlan0\n', 'lo\neth0\n', 'lo\neth0\nwlan0\n'):
            self.assertEqual(self.run_guard(INTERFACES=interfaces).returncode, 0)
        calls = self.events.read_text().splitlines()
        self.assertEqual(calls, ['--quiet k2-network status', 'parse']*3)

    def test_failed_preparation_blocks_start_before_parser(self):
        result = self.run_guard(PREPARED='no')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('preparation has not succeeded', result.stderr)
        self.assertNotIn('parse', self.events.read_text())

    def test_missing_empty_or_symlinked_profile_is_rejected(self):
        for kind in ('empty', 'missing', 'symlink'):
            if self.profile.exists() or self.profile.is_symlink():
                self.profile.unlink()
            if kind == 'empty':
                self.profile.touch()
            if kind == 'symlink':
                self.profile.symlink_to('/dev/null')
            self.assertNotEqual(self.run_guard().returncode, 0)
        self.assertFalse(self.events.exists())

    def test_unprotected_or_foreign_owned_profiles_are_rejected(self):
        for permissions in ('0:666', '1000:644', '0:664'):
            self.assertNotEqual(self.run_guard(OWNER_MODE=permissions).returncode, 0)
        self.assertFalse(self.events.exists())

    def test_invalid_or_empty_interface_list_is_rejected(self):
        self.assertNotEqual(self.run_guard(PARSE_OK='no').returncode, 0)
        self.assertNotEqual(self.run_guard(INTERFACES='').returncode, 0)

    def test_packaged_startup_hook_cannot_silently_override_the_gate(self):
        (self.root / 'etc/init.d/networking').write_text('start_pre () { :; }\n')
        with self.assertRaisesRegex(ValueError, 'already defines a startup hook'):
            layout.configure_network_readiness(self.root)

    def test_developer_archive_requires_the_guard(self):
        builder = runpy.run_path(str(ROOT / 'platform/build/build-developer-boot.py'))
        base, output = self.root / 'base.tar', self.root / 'output.tar'
        with tarfile.open(base, 'w'):
            pass
        with tarfile.open(output, 'w') as target, self.assertRaisesRegex(ValueError, 'startup guard'):
            builder['copy_base_archive'](base, target, set(), {}, False)
        with tarfile.open(base, 'w') as target:
            member = tarfile.TarInfo('usr/libexec/k2-unlocked/network-ready')
            content = b'#!/bin/sh\nexit 0\n'
            member.size, member.mode = len(content), 0o755
            target.addfile(member, io.BytesIO(content))
        names = set()
        with tarfile.open(output, 'w') as target:
            builder['copy_base_archive'](base, target, names, {}, False)
        self.assertIn('usr/libexec/k2-unlocked/network-ready', names)

    def test_developer_networking_uses_ordering_and_startup_gate(self):
        builder = runpy.run_path(str(ROOT / 'platform/build/build-developer-boot.py'))
        function = builder['developer_files']
        with patch.dict(function.__globals__, service_files=lambda *_: {}):
            files, _ = function(None)
        config = files['etc/conf.d/networking'][0].decode()
        self.assertIn('rc_after="k2-network k2-dev-wifi"', config)
        self.assertNotIn('rc_need=', config)
        self.assertIn('network-ready "$cfgfile"', config)
