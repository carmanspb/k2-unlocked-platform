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
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[2]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'compatibility-check' / {'install.py': 'installer', 'release-package.py': 'build'}.get(filename, 'runtime') / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class KernelTestSetup(unittest.TestCase):
    def test_default_install_refuses_public_parent_before_fetch(self):
        parent = self.directory / 'k2-unlocked'
        parent.mkdir()
        parent.chmod(0o755)
        target = parent / 'kernel-test'
        with mock.patch.object(self.installer, 'DEFAULT_DIRECTORY', str(target)), \
                mock.patch.object(self.installer, 'latest_release') as latest:
            with self.assertRaisesRegex(ValueError, 'root-owned directory with permissions 0700'):
                self.installer.install(None, 'example/kernel-project', target)
        latest.assert_not_called()
        self.assertFalse(target.exists())

    def test_shared_start_checks_logging_parent_before_creating_state(self):
        package = self.unpack()
        engine = mock.Mock()
        engine.check_logging_parent.side_effect = ValueError('Transaction state must be private and owned')
        with mock.patch.object(self.runner, 'PACKAGE', package), \
                self.assertRaisesRegex(ValueError, 'must be private and owned'):
            self.runner.start({'trial_kind': 'shared-kernel-rootfs'}, engine)
        engine.check_logging_parent.assert_called_once_with(package)
        engine.preflight.assert_not_called()
        self.assertFalse((package / 'state').exists())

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

    def test_kernel_bundle_preserves_the_versioned_boot_image(self):
        kernel = self.directory / 'kernel'
        kernel.mkdir()
        version = '6.18.66-k2unlocked-0.1.0'
        name = version + '.img'
        header = bytearray(2048)
        header[:8] = b'ANDROID!'
        struct.pack_into('<II', header, 36, 2048, 2)
        image = bytes(header).ljust(16 * 1024 * 1024, b'\0')
        digest = hashlib.sha256(image).hexdigest()
        (kernel / name).write_bytes(image)
        manifest = {'schema': 1, 'model': 'shared', 'models': ['k2-plus', 'k2-pro'],
                    'profile': 'standard', 'contains_printer_identity': False,
                    'module_release': version, 'boot_image': name, 'files': {name: digest}}
        path = kernel / 'manifest.json'
        path.write_text(json.dumps(manifest))
        trial = self.directory / 'trial'
        trial.mkdir()
        rootfs_name = 'rootfs.squashfs'
        rootfs_header = bytearray(96)
        rootfs_header[:4] = b'hsqs'
        struct.pack_into('<HH', rootfs_header, 28, 4, 0)
        struct.pack_into('<Q', rootfs_header, 40, 96)
        rootfs = bytes(rootfs_header)
        (trial / rootfs_name).write_bytes(rootfs)
        trial_record = {'schema': 1, 'profile': 'shared-compatibility', 'kernel_release': version,
                        'kernel_sha256': digest, 'files': {rootfs_name: hashlib.sha256(rootfs).hexdigest()}}
        trial_manifest = trial / 'manifest.json'
        trial_manifest.write_text(json.dumps(trial_record))
        package = self.directory / 'shared'
        self.builder.build('v-test', 'example/kernel-project', package, kernel=kernel, trial_rootfs=trial)
        target = self.directory / 'installed-shared'
        bundled = self.installer.unpack_bundle(package / 'kernel-test.zip', target,
                                               'v-test', 'example/kernel-project')
        self.assertEqual(bundled['kernel']['sha256'], digest)
        self.assertEqual((target / name).read_bytes(), image)
        self.assertEqual((target / rootfs_name).read_bytes(), rootfs)
        for normal, inactive in (('A', 'B'), ('B', 'A')):
            staged = self.runner.shared_payloads(target, bundled, normal)
            self.assertEqual(set(staged), {'boot' + inactive, 'rootfs' + inactive})
            self.assertEqual(staged['boot' + inactive]['sha256'], digest)
        (target / rootfs_name).write_bytes(rootfs + b'x')
        with self.assertRaisesRegex(ValueError, 'checksum differs'):
            self.runner.shared_payloads(target, bundled, 'A')
        qualification = self.directory / 'qualification.json'
        document = {'schema': 1, 'kernel_sha256': digest,
                    'rootfs_sha256': trial_record['files'][rootfs_name],
                    'models': {'k2-plus': {'recovery_verified': True}}}
        qualification.write_text(json.dumps(document))
        with self.assertRaisesRegex(ValueError, 'Qualification does not match'):
            self.builder.build('v-test', 'example/kernel-project', self.directory / 'single-model',
                               kernel=kernel, trial_rootfs=trial, qualification=qualification,
                               recovery_url='https://example.invalid/recovery')
        document['models']['k2-pro'] = {'recovery_verified': True}
        qualification.write_text(json.dumps(document))
        qualified = self.directory / 'qualified'
        self.builder.build('v-test', 'example/kernel-project', qualified, kernel=kernel,
                           trial_rootfs=trial, qualification=qualification,
                           recovery_url='https://example.invalid/recovery')
        installed = self.directory / 'qualified-install'
        shared_bundle = self.installer.unpack_bundle(qualified / 'kernel-test.zip', installed,
                                                     'v-test', 'example/kernel-project')
        self.assertEqual(shared_bundle['trial_kind'], 'shared-kernel-rootfs')
        with mock.patch.object(self.runner, 'PACKAGE', installed), \
                mock.patch.object(sys, 'path', [str(installed), *sys.path]):
            backend = self.runner.workflow(shared_bundle)
        self.assertEqual(backend.PURPOSE, 'shared-kernel-compatibility-trial')
        self.assertTrue(callable(backend.report))
        trial_record['kernel_sha256'] = '0' * 64
        trial_manifest.write_text(json.dumps(trial_record))
        with self.assertRaisesRegex(ValueError, 'different shared kernel'):
            self.builder.build('v-test', 'example/kernel-project', self.directory / 'wrong-rootfs',
                               kernel=kernel, trial_rootfs=trial)
        manifest['files'][name] = '0' * 64
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'does not match the kernel manifest'):
            self.builder.build('v-test', 'example/kernel-project', self.directory / 'bad', kernel=kernel)

    def test_shared_preflight_requires_factory_and_panel_agreement(self):
        release = '6.18.66-k2unlocked-0.1.0'
        name = release + '.img'
        digest = 'f' * 64
        manifest = {'files': {name: digest},
                    'kernel': {'filename': name, 'release': release, 'sha256': digest,
                               'models': ['k2-plus', 'k2-pro']}}
        panel = 'lcm_id=st7701_9bit_mipi_tjc_480_800'
        for code, compatible, command, expected in (
            ('F008', b'allwinner,t113_i', '', 'k2-plus'),
            ('F012', b'allwinner,t113_i', panel, 'k2-pro'),
            ('F021', b'allwinner,t113_i', '', None),
            ('F012', b'creality,k2pro', '', None),
            ('F008', b'allwinner,t113_i', panel, None),
            ('F012', b'creality,k2plus', panel, None),
            ('F012', b'allwinner,t113_i', panel + ' lcm_id=other', None),
        ):
            with self.subTest(code=code, compatible=compatible, command=command):
                stock = mock.Mock()
                stock.command.return_value = 'model = ' + code
                stock.read.side_effect = [compatible + b'\0', 'root=/dev/mmcblk0p6 ' + command]
                if expected:
                    self.assertEqual(self.runner.shared_preflight(manifest, stock), expected)
                else:
                    with self.assertRaises(ValueError):
                        self.runner.shared_preflight(manifest, stock)
                stock.command.assert_called_once_with(['/usr/bin/keybox', '-r', 'model'])

    def test_latest_selects_published_test_bundle_including_prereleases(self):
        assets = [{'name': name, 'state': 'uploaded'} for name in
                  ('kernel-test-install.py', 'kernel-test.zip', 'kernel-test.zip.sha256')]
        releases = [
            dict(tag_name='v0.2.0', published_at='2026-03-01T00:00:00Z', draft=False, assets=[]),
            dict(tag_name='v0.2.0-alpha.1', published_at='2026-02-01T00:00:00Z', draft=False,
                 prerelease=True, assets=assets),
            dict(tag_name='v0.3.0', published_at='2026-04-01T00:00:00Z', draft=True, assets=assets),
            dict(tag_name='v0.1.0', published_at='2026-01-01T00:00:00Z', draft=False, assets=assets),
        ]
        url = 'https://api.github.com/repos/example/kernel-project/releases?per_page=100'
        with mock.patch.object(self.installer.urllib.request, 'urlopen') as network:
            response = network.return_value.__enter__.return_value
            response.geturl.return_value = url
            response.read.return_value = json.dumps(releases).encode()
            self.assertEqual(self.installer.latest_release('example/kernel-project'), 'v0.2.0-alpha.1')
            self.assertEqual(network.call_args.args[0].full_url, url)
            response.read.return_value = b'[]'
            with self.assertRaisesRegex(ValueError, 'No published GitHub release'):
                self.installer.latest_release('example/kernel-project')

    def test_automatic_install_refuses_setup_only_bundle(self):
        target = self.directory / 'automatic'
        with mock.patch.object(self.installer, 'latest_release', return_value='v-test'):
            with mock.patch.object(self.installer, 'download',
                                   side_effect=lambda url, path, _limit: shutil.copyfile(
                                       self.assets / url.rsplit('/', 1)[-1], path)):
                with self.assertRaisesRegex(ValueError, 'does not offer a qualified boot workflow'):
                    self.installer.install(None, 'example/kernel-project', target)
        self.assertFalse(target.exists())

    def test_separately_obtained_archive_keeps_checksums_and_never_downloads(self):
        archive = self.assets / 'kernel-test.zip'
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        target = self.directory / 'local-package'
        with mock.patch.object(self.installer, 'download') as network:
            manifest, installed = self.installer.install('v-test', 'example/kernel-project', target, archive, digest)
        network.assert_not_called()
        self.assertEqual(installed, target)
        self.assertEqual(manifest['release'], 'v-test')
        with self.assertRaises(ValueError):
            self.installer.install('v-test', 'example/kernel-project', target, archive, digest)
        for checksum in (None, '0' * 64):
            destination = self.directory / ('invalid-local-' + str(checksum is None))
            with self.assertRaises(ValueError):
                self.installer.install('v-test', 'example/kernel-project', destination, archive, checksum)
            self.assertFalse(destination.exists())

    def test_installer_can_run_from_command_source_and_receive_zip_on_stdin(self):
        archive = (self.assets / 'kernel-test.zip').read_bytes()
        digest = hashlib.sha256(archive).hexdigest()
        target = self.directory / 'stdin-package'
        command = ['python3', '-B', '-c', (ROOT / 'compatibility-check/installer/install.py').read_text(),
                   '--release', 'v-test', '--repository', 'example/kernel-project',
                   '--archive', '-', '--sha256', digest, '--directory', str(target)]
        result = subprocess.run(command, input=archive, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        check = subprocess.run([str(target / 'kernel-test'), '--info'], capture_output=True)
        self.assertEqual(check.returncode, 0, check.stderr.decode())
        self.assertIn(b'setup only', check.stdout)
        self.assertFalse((target / 'state').exists())

    def test_short_bootstrap_reads_installer_then_preserves_archive_stdin(self):
        source = (ROOT / 'compatibility-check/installer/install.py').read_bytes()
        archive = (self.assets / 'kernel-test.zip').read_bytes()
        digest = hashlib.sha256(archive).hexdigest()
        # Some stock SSH servers reject a command containing the full source.
        # Only the short loader is a command argument; source and ZIP share stdin.
        loader = ('import sys;exec(compile(sys.stdin.buffer.read(' + str(len(source)) +
                  '),"<kernel-test-installer>","exec"))')
        self.assertLess(len(loader), 256)
        for checksum, succeeds in ((digest, True), ('0' * 64, False)):
            with self.subTest(valid_checksum=succeeds):
                target = self.directory / ('framed-' + str(succeeds))
                command = ['python3', '-B', '-c', loader, '--release', 'v-test',
                           '--repository', 'example/kernel-project', '--archive', '-',
                           '--sha256', checksum, '--directory', str(target)]
                result = subprocess.run(command, input=source + archive, capture_output=True)
                self.assertEqual(result.returncode == 0, succeeds, result.stderr.decode())
                self.assertEqual((target / 'kernel-test').is_file(), succeeds)
                self.assertFalse((target / 'state').exists())

    def test_stock_control_cli_uses_specific_warning_and_consent_then_same_report_action(self):
        package = self.unpack()
        self.runner.PACKAGE = package
        warning_name = 'WARNING-STOCK-CONTROL.txt'
        warning = (ROOT / 'compatibility-check/runtime' / warning_name).read_bytes()
        (package / warning_name).write_bytes(warning)
        manifest = {'release': 'v-test', 'trial_kind': 'stock-pair-control', 'stock_control_qualified': True,
                    'recovery_url': 'https://example.invalid/recovery',
                    'files': {warning_name: hashlib.sha256(warning).hexdigest(), 'rootfs.squashfs': 'f' * 64}}
        sample = {'safe_to_trial': True, 'model': 'Fixture K2 Plus', 'serial_number': '00000000000001',
                  'mac_address': '02:00:00:00:00:01', 'kernel_build': 'stock-fixture'}
        engine = SimpleNamespace(WARNING_FILE=warning_name, PURPOSE='stock-paired-recovery-control',
                                 preflight=mock.Mock(return_value=sample), start=mock.Mock(return_value=0),
                                 report=mock.Mock(return_value=0))
        with mock.patch.object(self.runner, 'package_manifest', return_value=manifest), \
                mock.patch.object(self.runner, 'stock_control', return_value=engine), \
                mock.patch.object(self.runner, 'workflow') as kernel_engine, \
                mock.patch.object(sys, 'argv', ['kernel-test', '--qualify-pair-recovery']), \
                mock.patch('builtins.input', return_value='I ACCEPT THE RISKS'), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(self.runner.main(), 0)
            self.assertIn('does not boot a new', output.getvalue())
            kernel_engine.assert_not_called()
        receipt = json.loads((package / 'state/consent.json').read_text())
        self.assertEqual(receipt['purpose'], 'stock-paired-recovery-control')
        self.assertEqual(receipt['rootfs_candidate_sha256'], 'f' * 64)
        self.assertEqual(receipt['warning_sha256'], hashlib.sha256(warning).hexdigest())
        engine.start.assert_called_once()
        with mock.patch.object(self.runner, 'package_manifest', return_value=manifest), \
                mock.patch.object(self.runner, 'stock_control', return_value=engine), \
                mock.patch.object(sys, 'argv', ['kernel-test', '--report']):
            self.assertEqual(self.runner.main(), 0)
        engine.report.assert_called_once_with(package, package / 'state')

    def test_stock_only_control_requires_qualification_and_verified_dependencies(self):
        with self.assertRaisesRegex(ValueError, 'no qualified stock-only'):
            self.runner.stock_control({'trial_kind': 'stock-pair-control', 'stock_control_qualified': False})
        with self.assertRaisesRegex(ValueError, 'missing verified files'):
            self.runner.stock_control({'trial_kind': 'stock-pair-control', 'stock_control_qualified': True, 'files': {}})

    def test_kernel_only_backend_cannot_accept_a_paired_trial_qualification(self):
        with self.assertRaisesRegex(ValueError, 'does not qualify kernel/rootfs'):
            self.runner.workflow({'workflow_qualified': True, 'trial_kind': 'kernel-rootfs'})

    def test_paired_flag_cannot_bypass_missing_verified_recovery_files(self):
        with self.assertRaisesRegex(ValueError, 'missing verified recovery'):
            self.runner.workflow({'trial_kind': 'kernel-rootfs', 'paired_workflow_qualified': True,
                                  'files': {'boot.img': 'a' * 64, 'rootfs.squashfs': 'b' * 64}})

    def test_real_paired_cli_loads_all_helpers_and_refuses_host_location_before_state(self):
        package = self.unpack()
        manifest = json.loads((package / 'release.json').read_text())
        manifest.update(trial_kind='kernel-rootfs', paired_workflow_qualified=True,
                        recovery_url='https://example.invalid/recovery')
        for name in ('pair_workflow.py', 'pair_image.py', 'pair_recovery.py', 'pair_control.py',
                     'pair_transaction.py', 'pair_storage.py', 'workflow.py', 'WARNING-PAIRED.txt'):
            data = (ROOT / 'compatibility-check/runtime' / name).read_bytes()
            (package / name).write_bytes(data)
            manifest['files'][name] = hashlib.sha256(data).hexdigest()
        data = (ROOT / 'compatibility-check/build/slot-log.py').read_bytes()
        (package / 'slot_log.py').write_bytes(data)
        manifest['files']['slot_log.py'] = hashlib.sha256(data).hexdigest()
        for name in ('qualification.json', 'pair-route.json', 'pair-route-evidence.json',
                     'pair-recovery.json', 'boot.img', 'rootfs.squashfs'):
            (package / name).write_bytes(b'{}')
            manifest['files'][name] = hashlib.sha256(b'{}').hexdigest()
        (package / 'release.json').write_text(json.dumps(manifest))
        result = subprocess.run([str(package / 'kernel-test'), '--start'], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'approved private UDISK directory', result.stderr)
        self.assertFalse((package / 'state').exists())
        self.assertFalse((package / 'kernel-test.lock').exists())

    def test_paired_cli_binds_specific_warning_and_both_candidates_to_consent(self):
        package = self.unpack()
        self.runner.PACKAGE = package
        name = 'WARNING-PAIRED.txt'
        warning = (ROOT / 'compatibility-check/runtime' / name).read_bytes()
        (package / name).write_bytes(warning)
        manifest = {'release': 'v-test', 'trial_kind': 'kernel-rootfs', 'paired_workflow_qualified': True,
                    'recovery_url': 'https://example.invalid/recovery',
                    'files': {name: hashlib.sha256(warning).hexdigest(), 'boot.img': 'a' * 64,
                              'rootfs.squashfs': 'b' * 64}}
        sample = {'safe_to_trial': True, 'model': 'Fixture K2 Plus', 'serial_number': '00000000000001',
                  'mac_address': '02:00:00:00:00:01', 'kernel_build': '6.18.66-k2-unlocked-minimal'}
        engine = SimpleNamespace(WARNING_FILE=name, PURPOSE='kernel-rootfs-compatibility-trial',
                                 preflight=mock.Mock(return_value=sample), start=mock.Mock(return_value=0),
                                 report=mock.Mock(return_value=0))
        with mock.patch.object(self.runner, 'package_manifest', return_value=manifest), \
                mock.patch.object(self.runner, 'paired_workflow', return_value=engine), \
                mock.patch.object(sys, 'argv', ['kernel-test', '--start']), \
                mock.patch('builtins.input', return_value='I ACCEPT THE RISKS, INCLUDING POTENTIAL DAMAGE'), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.runner.main(), 0)
        receipt = json.loads((package / 'state/consent.json').read_text())
        self.assertEqual(receipt['purpose'], engine.PURPOSE)
        self.assertEqual(receipt['acknowledgment'], 'I ACCEPT THE RISKS, INCLUDING POTENTIAL DAMAGE')
        self.assertEqual(receipt['candidate_sha256'], 'a' * 64)
        self.assertEqual(receipt['rootfs_candidate_sha256'], 'b' * 64)
        self.assertEqual(receipt['warning_sha256'], hashlib.sha256(warning).hexdigest())
        engine.start.assert_called_once()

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
        with mock.patch('builtins.input', return_value='I ACCEPT THE RISKS, INCLUDING POTENTIAL DAMAGE'), contextlib.redirect_stdout(io.StringIO()):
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
        with mock.patch('builtins.input', return_value='I ACCEPT THE RISKS, INCLUDING POTENTIAL DAMAGE'), contextlib.redirect_stdout(output):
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
