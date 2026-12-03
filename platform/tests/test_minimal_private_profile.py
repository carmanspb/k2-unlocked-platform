# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Synthetic private inputs only; no real credentials, radio or printer access."""
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('private_profile', ROOT / 'compatibility-check/developer/minimal-private-profile.py')
profile = importlib.util.module_from_spec(spec)
spec.loader.exec_module(profile)


class PrivateProfile(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.mac = '02:00:00:00:00:01'
        self.firmware = self.write('firmware.bin', b'43456 FWID synthetic firmware fixture' * 3)
        self.nvram = self.write('nvram.txt', b'boardrev=0x1101\nboardtype=0x073e\nccode=DE\nregrev=0\nmacaddr=00:90:4c:c5:12:38\n')
        self.identity = self.write('identity.json', json.dumps({'model': 'k2-plus', 'source': 'observed-stock-wlan0', 'mac': self.mac}).encode())
        self.radio = self.root / 'radio'
        profile.wireless.create(SimpleNamespace(firmware=self.firmware, nvram=self.nvram, identity=self.identity, output=self.radio))
        self.host = self.write('host.key', struct.pack('>I', 11) + b'ssh-ed25519' + struct.pack('>I', 64) + b'x' * 64)
        self.output = self.root / 'private'

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data); path.chmod(0o600)
        return path

    def create(self, country='US', ssid='Synthetic Wi-Fi', secret='synthetic-test-passphrase', output=None,
               ssh_password='synthetic-ssh-password'):
        # US is synthetic test data, never an inferred printer country.
        return profile.create(country, ssid, secret, ssh_password, self.host, self.radio, output or self.output)

    def test_invalid_ssh_password_never_creates_a_profile(self):
        for value in ('short', 'password\nextra', 'password\x00extra', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.create(ssh_password=value)
            self.assertFalse(self.output.exists())

    def stock_country_baseline(self, mac=None, status='resolved'):
        selected = {'country': 'CN', 'ccode': 'CN', 'revision': 38, 'source': 'stock-wl-country'}
        value = {'schema': 2, 'errors': [], 'network': {'wlan0': {'address': mac or self.mac}},
                 'wifi_regulatory': {'status': status, 'selected': selected,
                                     'firmware': {key: selected[key] for key in ('country', 'ccode', 'revision')},
                                     'kernel': {'global_country': '00', 'phys': []}}}
        return self.write('stock.json', json.dumps(value).encode())

    def test_profile_uses_observed_stock_country_and_revision_without_prompt(self):
        observed = profile.country_from_baseline(self.stock_country_baseline(), self.radio)
        profile.create(observed['global_country'], 'Synthetic Wi-Fi', 'synthetic-test-passphrase',
                       'synthetic-ssh-password', self.host, self.radio, self.output,
                       stock_regulatory=observed)
        files = profile.load(self.output)
        self.assertEqual(files['country'], b'00\n')
        self.assertIn(b'country=00\n', files['wpa_supplicant.conf'])
        self.assertIn(b'ccode=CN\nregrev=38\n', files[profile.wireless.NVRAM])
        self.assertIn(b'boardrev=0x1101\n', files[profile.wireless.NVRAM])
        self.assertEqual(struct.unpack('<5I', files['radio-country.get'][:20]), (262, 12, 20, 0, 0))
        self.assertEqual(files['radio-country.expected'].hex(),
                         '10000200434e000026000000434e0000060001000c000000')

    def test_country_from_another_radio_or_unresolved_baseline_is_rejected(self):
        with self.assertRaises(ValueError):
            profile.country_from_baseline(self.stock_country_baseline(mac='02:00:00:00:00:02'), self.radio)
        with self.assertRaises(ValueError):
            profile.country_from_baseline(self.stock_country_baseline(status='conflicting'), self.radio)

    def test_country_getter_cannot_be_changed_to_a_setter(self):
        observed = profile.country_from_baseline(self.stock_country_baseline(), self.radio)
        profile.create('00', 'Synthetic Wi-Fi', 'synthetic-test-passphrase', 'synthetic-ssh-password',
                       self.host, self.radio, self.output, stock_regulatory=observed)
        path = self.output / 'radio-country.get'
        data = bytearray(path.read_bytes())
        struct.pack_into('<I', data, 12, 1)
        path.write_bytes(data)
        manifest_path = self.output / 'manifest.json'
        manifest = json.loads(manifest_path.read_text())
        manifest['files'][path.name] = hashlib.sha256(data).hexdigest()
        manifest_path.write_text(json.dumps(manifest))
        with self.assertRaises(ValueError):
            profile.load(self.output)

    def test_unexpected_regulatory_metadata_is_not_copied(self):
        path = self.stock_country_baseline()
        value = json.loads(path.read_text())
        value['wifi_regulatory']['selected']['account'] = 'must-not-be-copied'
        path.write_text(json.dumps(value))
        with self.assertRaises(ValueError):
            profile.country_from_baseline(path, self.radio)

    def test_malformed_baseline_containers_are_rejected_cleanly(self):
        path = self.stock_country_baseline()
        valid = json.loads(path.read_text())
        for value in ([], dict(valid, network=[]), dict(valid, wifi_regulatory=[])):
            with self.subTest(value=value):
                path.write_text(json.dumps(value))
                with self.assertRaises(ValueError):
                    profile.country_from_baseline(path, self.radio)

    def test_claimed_resolution_cannot_hide_conflicting_countries(self):
        path = self.stock_country_baseline()
        value = json.loads(path.read_text())
        value['wifi_regulatory']['kernel']['global_country'] = 'US'
        path.write_text(json.dumps(value))
        with self.assertRaises(ValueError):
            profile.country_from_baseline(path, self.radio)

    def test_roundtrip_is_private_non_distributable_and_excludes_client_keys_and_plaintext(self):
        manifest = self.create()
        files = profile.load(self.output)
        self.assertTrue(manifest['contains_credentials'])
        self.assertFalse(manifest['distributable'])
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o700)
        self.assertTrue(all(p.stat().st_mode & 0o777 == 0o600 for p in self.output.iterdir()))
        self.assertNotIn(b'synthetic-test-passphrase', files['wpa_supplicant.conf'])
        self.assertNotIn(b'Synthetic Wi-Fi', files['wpa_supplicant.conf'])
        self.assertNotIn('authorized_keys', files)
        self.assertNotIn(b'synthetic-ssh-password', files['ssh_password_hash'])
        self.assertTrue(profile.valid_password_hash(files['ssh_password_hash']))
        self.assertIn(b'country=US\n', files['wpa_supplicant.conf'])
        self.assertIn(b'ccode=DE\n', files[profile.wireless.NVRAM])
        self.assertIn(('macaddr=' + self.mac).encode(), files[profile.wireless.NVRAM])
        self.assertIn(b'macaddr=00:90:4c:c5:12:38', self.nvram.read_bytes(), 'Original firmware inputs stay unchanged')

    def test_missing_placeholder_or_lowercase_country_cannot_create_profile(self):
        for value in (None, '', '99', 'ZZ', 'XX', 'us'):
            with self.subTest(country=value), self.assertRaises(ValueError):
                self.create(country=value)
            self.assertFalse(self.output.exists())

    def test_ssid_injection_is_encoded_as_data(self):
        ssid = 'test"\nnetwork={}'
        self.create(ssid=ssid)
        data = profile.load(self.output)['wpa_supplicant.conf']
        self.assertEqual(data.count(b'network={'), 1)
        self.assertIn(b'ssid=' + ssid.encode().hex().encode(), data)

    def test_private_output_cannot_be_inside_checkout(self):
        path = ROOT / 'work/private-profile-must-not-be-created'
        with self.assertRaisesRegex(ValueError, 'outside Git'):
            self.create(output=path)
        self.assertFalse(path.exists())

    def test_populated_git_directory_and_worktree_pointer_are_rejected(self):
        for kind in ('directory', 'worktree'):
            with self.subTest(kind=kind):
                checkout = self.root / kind
                checkout.mkdir()
                marker = checkout / '.git'
                if kind == 'directory':
                    marker.mkdir()
                    (marker / 'HEAD').write_text('ref: refs/heads/main\n')
                else:
                    marker.write_text('gitdir: /synthetic/worktree\n')
                with self.assertRaisesRegex(ValueError, 'outside Git'):
                    self.create(output=checkout / 'private')
                self.assertFalse((checkout / 'private').exists())

    def test_empty_metadata_placeholder_is_not_a_checkout(self):
        folder = self.root / 'placeholder'
        folder.mkdir()
        (folder / '.git').mkdir()
        self.create(output=folder / 'private')
        self.assertTrue(profile.load(folder / 'private'))

    def test_mismatched_country_is_rejected_even_with_updated_file_checksum(self):
        self.create()
        p = self.output / 'wpa_supplicant.conf'
        p.write_bytes(p.read_bytes().replace(b'country=US', b'country=DE'))
        m = json.loads((self.output / 'manifest.json').read_text())
        m['files'][p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
        (self.output / 'manifest.json').write_text(json.dumps(m))
        with self.assertRaisesRegex(ValueError, 'Noncanonical'):
            profile.load(self.output)

    def test_loose_secret_permissions_and_symlink_host_key_are_rejected(self):
        self.host.chmod(0o644)
        with self.assertRaises(ValueError):
            self.create()
        self.host.chmod(0o600)
        other = self.root / 'other.key'
        self.host.rename(other)
        self.host.symlink_to(other)
        with self.assertRaises(ValueError):
            self.create()
        self.assertFalse(self.output.exists())

    def test_tampered_private_files_are_rejected_before_use(self):
        self.create()
        (self.output / 'country').write_bytes(b'DE\n')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            profile.load(self.output)
