"""Private synthetic seed preparation; no network, firmware or printer I/O."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('system_state', ROOT / 'scripts/assemble/prepare-system-state.py')
state = importlib.util.module_from_spec(spec)
spec.loader.exec_module(state)


class SystemState(unittest.TestCase):
    def test_stock_import_copies_only_the_observed_ethernet_mac(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            baseline = root / 'baseline.json'
            baseline.write_text(json.dumps(dict(schema=2, errors=[], network={
                'eth0': {'address': '02:00:00:00:00:01'}}, ignored_private_field='not copied')))
            baseline.chmod(0o600)
            output = root / 'seed'
            state.create(output, 'synthetic-password', stock_baseline=baseline)
            self.assertEqual((output / 'system/platform/network/eth0.mac').read_bytes(), b'02:00:00:00:00:01\n')
            manifest = json.loads((output / 'manifest.json').read_text())
            self.assertTrue(manifest['contains_printer_identity'])
            for path in output.rglob('*'):
                if path.is_file(): self.assertNotIn(b'not copied', path.read_bytes())

    def test_invalid_or_incomplete_stock_identity_does_not_publish_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            baseline = root / 'baseline.json'
            for mac, errors in (('03:00:00:00:00:01', []), ('00:00:00:00:00:00', []),
                                ('02:00:00:00:00:01', ['incomplete baseline'])):
                baseline.write_text(json.dumps(dict(schema=2, errors=errors, network={'eth0': {'address': mac}})))
                baseline.chmod(0o600)
                with self.assertRaises(ValueError):
                    state.create(root / 'seed', 'synthetic-password', stock_baseline=baseline)
                self.assertFalse((root / 'seed').exists())

    def test_output_appearing_at_publication_is_not_replaced_even_when_empty(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'seed'
            publish = state.publish_directory
            def competing_output(source, target):
                target.mkdir(mode=0o700)
                publish(source, target)
            with mock.patch.object(state, 'publish_directory', side_effect=competing_output), self.assertRaises(FileExistsError):
                state.create(output, 'synthetic-password')
            self.assertEqual(list(output.iterdir()), [])
            self.assertEqual(list(Path(temporary).iterdir()), [output])

    def test_seed_is_private_contains_only_owned_subdirectories_and_verifiable_hash(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'seed'
            password = 'synthetic-platform-password'
            state.create(output, password)
            manifest = json.loads((output / 'manifest.json').read_text())
            self.assertTrue(manifest['contains_credentials'])
            self.assertFalse(manifest['distributable'])
            self.assertFalse(manifest['installable'])
            self.assertEqual(set(manifest['files']), {'system/platform/hostname',
                'system/platform/schema', 'system/platform/private/root-password.sha512', 'system/root-home/.profile'})
            self.assertEqual(manifest['links']['printer_data/gcodes'], '/mnt/UDISK/printer_data/gcodes')
            self.assertEqual(manifest['links']['system/root-home/system'], '/mnt/UDISK/.k2-unlocked/system')
            links = {path.relative_to(output).as_posix(): str(path.readlink())
                     for path in output.rglob('*') if path.is_symlink()}
            self.assertEqual(links, manifest['links'])
            self.assertEqual(len(links), 8)
            for path in (output, *output.rglob('*')):
                if path.is_symlink():
                    continue
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700 if path.is_dir() else 0o600)
                if path.is_file():
                    self.assertNotIn(password.encode(), path.read_bytes())
            for name, expected in manifest['files'].items():
                self.assertEqual(hashlib.sha256((output / name).read_bytes()).hexdigest(), expected)
            hashed = (output / 'system/platform/private/root-password.sha512').read_bytes()
            self.assertTrue(state.private.valid_password_hash(hashed))
            checked = subprocess.run(['openssl', 'passwd', '-6', '-salt', hashed.decode().split('$')[2], '-stdin'],
                input=password.encode() + b'\n', check=True, capture_output=True).stdout
            self.assertEqual(checked, hashed)
            self.assertEqual((output / 'system/platform/schema').read_bytes(), b'2\n')

    def test_existing_state_and_host_keys_are_never_merged_or_replaced(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'seed'
            output.mkdir(mode=0o700)
            original = output / 'existing-host-key'
            original.write_bytes(b'synthetic persistent key fixture')
            with self.assertRaises(ValueError):
                state.create(output, 'synthetic-password')
            self.assertEqual(original.read_bytes(), b'synthetic persistent key fixture')
            self.assertEqual(list(output.iterdir()), [original])

    def test_bad_password_or_hostname_does_not_publish_partial_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / 'seed'
            for password, hostname in (('short', 'valid'), ('synthetic-password', '../unsafe'),
                ('synthetic-password', 'invalid\nhost'), ('synthetic-password', '-invalid')):
                with self.subTest(hostname=hostname), self.assertRaises(ValueError):
                    state.create(output, password, hostname)
                self.assertFalse(output.exists())
            self.assertEqual(list(Path(temporary).iterdir()), [])

    def test_private_reader_refuses_links_permissions_and_oversized_input(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'password'
            path.write_bytes(b'synthetic-password')
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                state.private.private_read(path, 128)
            path.chmod(0o600)
            link = path.with_name('link')
            link.symlink_to(path)
            with self.assertRaises(ValueError):
                state.private.private_read(link, 128)
            with self.assertRaises(ValueError):
                state.private.private_read(path, 2)
            self.assertEqual(state.private.private_read(path, 128), b'synthetic-password')
            os.link(path, path.with_name('hardlink'))
            with self.assertRaises(ValueError):
                state.private.private_read(path, 128)
