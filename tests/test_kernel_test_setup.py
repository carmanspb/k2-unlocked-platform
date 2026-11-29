"""Release setup, local-file verification and consent tests; no printer/network access."""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'kernel-test' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class KernelTestSetup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.installer = load('installer', 'install.py')
        self.builder = load('bundle_builder', 'release-package.py')
        self.runner = load('test_runner', 'kernel_test.py')
        self.assets = self.directory / 'release'
        self.builder.build('v-test', 'example/kernel-project', self.assets)

    def unpack(self):
        destination = self.directory / 'installed'
        self.installer.unpack_bundle(self.assets / 'kernel-test.zip', destination,
                                     'v-test', 'example/kernel-project')
        return destination

    def test_bundle_is_reproducible_and_runtime_is_offline(self):
        other = self.directory / 'second'
        self.builder.build('v-test', 'example/kernel-project', other)
        self.assertEqual((other / 'kernel-test.zip').read_bytes(), (self.assets / 'kernel-test.zip').read_bytes())
        package = self.unpack()
        result = subprocess.run([str(package / 'kernel-test'), '--info'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('setup only', result.stdout)
        for stage in ['--start', '--report']:
            result = subprocess.run([str(package / 'kernel-test'), stage], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('no qualified', result.stderr)
        self.assertFalse((package / 'state').exists())

    def test_installer_fetches_only_the_selected_release_and_refuses_existing_state(self):
        urls = []
        def fetch(url, target, limit):
            urls.append(url)
            shutil.copyfile(self.assets / url.rsplit('/', 1)[1], target)
        destination = self.directory / 'installed'
        with mock.patch.object(self.installer, 'download', side_effect=fetch):
            manifest, actual = self.installer.install('v-test', 'example/kernel-project', destination)
        self.assertEqual(actual, destination)
        self.assertEqual(manifest['release'], 'v-test')
        self.assertEqual(urls, [
            'https://github.com/example/kernel-project/releases/download/v-test/kernel-test.zip.sha256',
            'https://github.com/example/kernel-project/releases/download/v-test/kernel-test.zip'])
        (destination / 'recovery-backup').write_text('keep')
        with mock.patch.object(self.installer, 'download') as download, self.assertRaises(ValueError):
            self.installer.install('v-test', 'example/kernel-project', destination)
        download.assert_not_called()
        self.assertEqual((destination / 'recovery-backup').read_text(), 'keep')

    def test_unavailable_release_leaves_no_installation(self):
        target = self.directory / 'missing'
        with mock.patch.object(self.installer, 'download', side_effect=ValueError('Unavailable')), self.assertRaises(ValueError):
            self.installer.install('v-test', 'example/kernel-project', target)
        self.assertFalse(target.exists())
        self.assertFalse(list(self.directory.glob('.kernel-test-install-*')))

    def test_checksum_failure_never_installs(self):
        def fetch(url, target, limit):
            if url.endswith('.sha256'):
                target.write_text('0' * 64 + '  kernel-test.zip\n')
            else:
                shutil.copyfile(self.assets / 'kernel-test.zip', target)
        with mock.patch.object(self.installer, 'download', side_effect=fetch), self.assertRaises(ValueError):
            self.installer.install('v-test', 'example/kernel-project', self.directory / 'bad')
        self.assertFalse((self.directory / 'bad').exists())

    def test_unlisted_traversal_and_symlink_entries_are_refused(self):
        for name, mode in [('extra-file', stat.S_IFREG), ('../escape', stat.S_IFREG), ('link', stat.S_IFLNK)]:
            with self.subTest(name=name):
                archive = self.directory / ('bad-' + str(mode) + '-' + name.replace('/', '_') + '.zip')
                shutil.copyfile(self.assets / 'kernel-test.zip', archive)
                with zipfile.ZipFile(archive, 'a') as bundle:
                    entry = zipfile.ZipInfo(name)
                    entry.create_system = 3
                    entry.external_attr = (mode | 0o644) << 16
                    bundle.writestr(entry, 'outside')
                with self.assertRaises(ValueError):
                    self.installer.unpack_bundle(archive, self.directory / 'bad-extract', 'v-test', 'example/kernel-project')
                self.assertFalse((self.directory / 'escape').exists())

    def test_release_helpers_keep_owner_execution_without_setuid_permissions(self):
        with zipfile.ZipFile(self.assets / 'kernel-test.zip') as bundle:
            entries = {name: bundle.read(name) for name in bundle.namelist()}
        helper = b'#!/bin/sh\nexit 0\n'
        manifest = json.loads(entries['release.json'])
        manifest['files']['payload/helper'] = hashlib.sha256(helper).hexdigest()
        entries['release.json'] = json.dumps(manifest).encode()
        entries['payload/helper'] = helper
        archive = self.directory / 'with-helper.zip'
        with zipfile.ZipFile(archive, 'w') as bundle:
            for name, data in entries.items():
                entry = zipfile.ZipInfo(name)
                entry.create_system = 3
                entry.external_attr = (stat.S_IFREG | (0o6755 if name == 'payload/helper' else 0o644)) << 16
                bundle.writestr(entry, data)
        target = self.directory / 'helper-package'
        self.installer.unpack_bundle(archive, target, 'v-test', 'example/kernel-project')
        self.assertEqual((target / 'payload/helper').stat().st_mode & 0o7777, 0o700)
        self.assertEqual((target / 'WARNING.txt').stat().st_mode & 0o777, 0o600)

    def test_wrong_release_or_missing_modified_runtime_is_refused(self):
        with self.assertRaises(ValueError):
            self.installer.unpack_bundle(self.assets / 'kernel-test.zip', self.directory / 'wrong',
                                         'other-release', 'example/kernel-project')
        package = self.unpack()
        self.runner.PACKAGE = package
        self.runner.package_manifest()
        (package / 'WARNING.txt').write_text('changed')
        with self.assertRaises(ValueError):
            self.runner.package_manifest()
        (package / 'WARNING.txt').unlink()
        with self.assertRaises(ValueError):
            self.runner.package_manifest()

    def test_safety_block_cannot_be_overridden_by_acknowledgment(self):
        package = self.unpack()
        self.runner.PACKAGE = package
        engine = SimpleNamespace(preflight=mock.Mock(return_value={'safe_to_trial': False}),
                                 report=mock.Mock(return_value=1), start=mock.Mock())
        with mock.patch('builtins.input') as acknowledge, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.runner.start({'release': 'v-test'}, engine), 1)
        acknowledge.assert_not_called()
        engine.start.assert_not_called()
        self.assertFalse((package / 'state/consent.json').exists())

    def test_declining_risk_never_authorizes_start(self):
        package = self.unpack()
        self.runner.PACKAGE = package
        baseline = {'safe_to_trial': True, 'model': 'Synthetic K2', 'serial_number': '<DEVICE_SERIAL>',
                    'mac_address': '02:00:00:00:00:01', 'kernel_build': 'synthetic-build'}
        engine = SimpleNamespace(preflight=mock.Mock(return_value=baseline), start=mock.Mock())
        manifest = {'release': 'v-test', 'recovery_url': 'https://example.invalid/recovery'}
        with mock.patch('builtins.input', return_value='yes'), contextlib.redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
            self.runner.start(manifest, engine)
        engine.start.assert_not_called()
        self.assertFalse((package / 'state/consent.json').exists())

    def test_consent_is_bound_to_machine_build_and_warning(self):
        package = self.unpack()
        self.runner.PACKAGE = package
        # Synthetic identifiers, unrelated to a printer or account.
        baseline = {'safe_to_trial': True, 'model': 'Synthetic K2', 'serial_number': '<DEVICE_SERIAL>',
                    'mac_address': '02:00:00:00:00:01', 'kernel_build': 'synthetic-build'}
        engine = SimpleNamespace(preflight=mock.Mock(return_value=baseline), start=mock.Mock(return_value=0))
        manifest = {'release': 'v-test', 'recovery_url': 'https://example.invalid/recovery', 'warning_version': 1}
        with mock.patch('builtins.input', return_value='I ACCEPT THE RISKS'), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.runner.start(manifest, engine), 0)
        receipt = json.loads((package / 'state/consent.json').read_text())
        for key in ['serial_number', 'mac_address', 'kernel_build']:
            self.assertEqual(receipt[key], baseline[key])
        self.assertEqual(receipt['warning_version'], 1)
        self.assertTrue(receipt['accepted'])
        self.assertEqual(receipt['warning_sha256'], hashlib.sha256((package / 'WARNING.txt').read_bytes()).hexdigest())
        self.assertEqual((package / 'state/consent.json').stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            self.runner.start(manifest, engine)

    def test_supervised_wait_is_displayed_and_recorded(self):
        package = self.unpack()
        self.runner.PACKAGE = package
        baseline = {'safe_to_trial': True, 'model': 'Synthetic K2', 'serial_number': '<DEVICE_SERIAL>',
                    'mac_address': '02:00:00:00:00:01', 'kernel_build': 'synthetic-build'}
        engine = SimpleNamespace(preflight=mock.Mock(return_value=baseline), start=mock.Mock(return_value=0))
        manifest = {'release': 'v-test', 'recovery_url': 'https://example.invalid/recovery', 'recovery_wait_seconds': 390}
        output = io.StringIO()
        with mock.patch('builtins.input', return_value='I ACCEPT THE RISKS'), contextlib.redirect_stdout(output):
            self.assertEqual(self.runner.start(manifest, engine), 0)
        self.assertIn('6 minutes 30 seconds', output.getvalue())
        self.assertEqual(json.loads((package / 'state/consent.json').read_text())['recovery_wait_seconds'], 390)

    def test_unsupported_wait_never_authorizes_trial(self):
        package = self.unpack()
        self.runner.PACKAGE = package
        baseline = {'safe_to_trial': True, 'model': 'Synthetic K2', 'serial_number': '<DEVICE_SERIAL>',
                    'mac_address': '02:00:00:00:00:01', 'kernel_build': 'synthetic-build'}
        engine = SimpleNamespace(preflight=mock.Mock(return_value=baseline), start=mock.Mock())
        manifest = {'release': 'v-test', 'recovery_url': 'https://example.invalid/recovery', 'recovery_wait_seconds': 900}
        with mock.patch('builtins.input') as acknowledge, self.assertRaises(ValueError):
            self.runner.start(manifest, engine)
        acknowledge.assert_not_called()
        engine.start.assert_not_called()


if __name__ == '__main__':
    unittest.main()
