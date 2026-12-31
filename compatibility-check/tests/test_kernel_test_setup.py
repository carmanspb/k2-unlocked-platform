# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Release setup, local-file verification and consent tests; no printer/network access."""
import contextlib
import hashlib
import importlib.util
import io
from itertools import product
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


def stock_fixture(source):
    return source.replace('import subprocess\n', 'import subprocess\nfrom unittest.mock import Mock\n'
                          'subprocess.check_output = Mock(side_effect=["model = F008", "1.1.5.5"])\n', 1)


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'compatibility-check' / {'install.py': 'installer', 'release-package.py': 'build'}.get(filename, 'runtime') / filename)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, 'path', [str(Path(spec.origin).parent), *sys.path]):
        spec.loader.exec_module(module)
    return module


class KernelTestSetup(unittest.TestCase):
    def test_stock_only_guard_rejects_k2_unlocked_markers(self):
        stock = SimpleNamespace(read=mock.Mock(return_value=b'root=/dev/mmcblk0p6'))
        with mock.patch.object(self.runner.Path, 'is_dir', return_value=True):
            with self.assertRaisesRegex(ValueError, 'Reboot into stock Creality'):
                self.runner.require_stock_firmware(stock)
        stock.read.return_value = b'root=/dev/mmcblk0p6 k2_dev_origin=stock'
        with mock.patch.object(self.runner.Path, 'is_dir', return_value=False):
            with self.assertRaisesRegex(ValueError, 'Reboot into stock Creality'):
                self.runner.require_stock_firmware(stock)
        stock.read.return_value = b'root=/dev/mmcblk0p6'
        with mock.patch.object(self.runner.Path, 'is_dir', return_value=False):
            self.runner.require_stock_firmware(stock)

    def test_report_refuses_k2_unlocked_before_loading_workflow(self):
        with mock.patch.object(self.runner, 'require_stock_firmware', side_effect=ValueError('stock only')), \
                mock.patch.object(self.runner, 'workflow') as workflow:
            with self.assertRaisesRegex(ValueError, 'stock only'):
                self.runner.run_locked({}, SimpleNamespace(report=True, start=False, reuse_staged=False))
        workflow.assert_not_called()

    def test_inventory_before_launcher_lock(self):
        cases = [('F008', '1.1.5.4'), ('F012', '1.1.8.2'), ('F021', '1.1.0.53'), ('F012', 'unknown')]
        for model, version in cases:
            for action in ([], ['--start'], ['--preflight'], ['--hardware-report']):
                with self.subTest(model=model, action=action), mock.patch.object(sys, 'argv', ['check', *action]), \
                        mock.patch.object(subprocess, 'check_output', side_effect=['model = ' + model, version]), \
                        mock.patch.object(self.installer, 'launcher_lock') as lock, \
                        mock.patch.object(self.installer.Stock, 'command', side_effect=[
                            'model = ' + model, 'board = CR0CN200400C10', 'struct_ver = 0', version]), \
                        mock.patch.object(self.installer.Stock, 'read', side_effect=OSError('secret-path-fixture')), \
                        contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as out:
                    self.check_inventory_exit(model, action)
                lock.assert_not_called()
                self.assertIn('model: ' + model, out.getvalue())
                self.assertIn('printer_compatibility.yml', out.getvalue())
                self.assertNotIn('secret-path-fixture', out.getvalue())

    def check_inventory_exit(self, model, action):
        if model == 'F021' or action == ['--hardware-report']:
            self.installer.main()
        else:
            with self.assertRaises(SystemExit) as stopped:
                self.installer.main()
            self.assertEqual(stopped.exception.code, 1)

    def test_standalone_report_embeds_generated_inventory(self):
        # Exact generation is checked by platform-tests against the local or
        # immutable promoted source. The public launcher is standalone.
        launcher = (ROOT / 'compatibility-check/installer/install.py').read_text()
        self.assertIn('# BEGIN GENERATED INVENTORY (shared/baseline.py)\nclass Stock:', launcher)
        self.assertIn('def support_value(', launcher)
        self.assertIn('def inventory_lines(', launcher)
        self.assertIn('# END GENERATED INVENTORY', launcher)

    def test_setup_shows_start_and_report_commands(self):
        with mock.patch.object(sys, 'argv', ['kernel-test.py', '--directory', str(self.directory / 'bundle')]), \
                mock.patch.object(self.installer, 'install', return_value=(
                    {'release': 'v-test', 'workflow_qualified': True,
                     'trial_kind': 'shared-kernel-rootfs'}, self.directory)), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            with mock.patch.object(subprocess, 'check_output', side_effect=['model = F008', '1.1.5.5']):
                self.installer.main()
        self.assertIn('python3 kernel-test.py --start', output.getvalue())
        self.assertIn('python3 kernel-test.py --report', output.getvalue())

    def test_report_announces_bundle_verification_before_reading_files(self):
        output = io.StringIO()

        def read_manifest():
            self.assertIn('[1/3] Verifying the compatibility bundle for the report…', output.getvalue())
            raise ValueError('Invalid bundle')

        with mock.patch.object(sys, 'argv', ['kernel-test', '--report']), \
                mock.patch.object(self.runner, 'package_manifest', side_effect=read_manifest), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as stopped:
                self.runner.main()
        self.assertEqual(stopped.exception.code, 1)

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

    @contextlib.contextmanager
    def managed_workspace(self, parent, uid=0):
        owner = parent / 'kernel-test'
        target = owner / 'bundle'
        original = Path.lstat

        def root_fixture(path, *args, **kwargs):
            info = original(path, *args, **kwargs)
            if path in (parent, owner):
                return SimpleNamespace(st_mode=info.st_mode, st_uid=uid if path == parent else 0)
            return info

        with (mock.patch.object(self.installer, 'TEST_DIRECTORY', owner),
              mock.patch.object(self.installer, 'DEFAULT_DIRECTORY', str(target)),
              mock.patch.object(Path, 'lstat', new=root_fixture),
              mock.patch.object(self.installer.os, 'geteuid', return_value=0)):
            yield owner, target

    def test_existing_shared_parent_755_setup_preserves_private_child(self):
        parent = self.directory / 'k2-unlocked'
        parent.mkdir()
        parent.chmod(0o755)
        installation = parent / 'installation'
        installation.mkdir(mode=0o700)
        sentinel = installation / 'keep'
        sentinel.write_text('previous installation')
        source = self.assets / 'kernel-test.zip'
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        with self.managed_workspace(parent) as (owner, target):
            with mock.patch.object(sys, 'argv', [
                    'kernel-test.py', '--repository', 'example/kernel-project', '--release', 'v-test',
                    '--archive', str(source), '--sha256', digest]), \
                    mock.patch.object(subprocess, 'check_output', side_effect=['model = F008', '1.1.5.5']), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.installer.main()
            self.assertTrue((target / 'release.json').is_file())
            self.assertEqual(stat.S_IMODE(owner.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(parent.stat().st_mode), 0o755)
        self.assertEqual(sentinel.read_text(), 'previous installation')

    def lock_workspace(self, target):
        with self.installer.launcher_lock(target):
            self.fail('Unsafe compatibility workspace was locked')

    def test_shared_parent_rejects_unsafe_mode_or_owner_before_fetch(self):
        parent = self.directory / 'k2-unlocked'
        parent.mkdir()
        for mode, uid in ((0o775, 0), (0o757, 0), (0o755, 1000)):
            with self.subTest(mode=mode, uid=uid):
                parent.chmod(mode)
                with self.managed_workspace(parent, uid=uid) as (owner, target), \
                        mock.patch.object(self.installer, 'latest_release') as latest:
                    self.assertRaisesRegex(ValueError, 'root-owned directory not writable',
                                           self.installer.install, None, 'example/kernel-project', target)
                    self.assertRaisesRegex(ValueError, 'root-owned directory not writable',
                                           self.lock_workspace, target)
                latest.assert_not_called()
                self.assertFalse(owner.exists())
                self.assertEqual(stat.S_IMODE(parent.stat().st_mode), mode)

    def test_shared_parent_rejects_symlink_without_touching_target(self):
        real = self.directory / 'unrelated'
        real.mkdir(mode=0o700)
        parent = self.directory / 'k2-unlocked'
        parent.symlink_to(real, target_is_directory=True)
        with self.managed_workspace(parent) as (_, target), \
                mock.patch.object(self.installer, 'latest_release') as latest:
            with self.assertRaisesRegex(ValueError, 'Unsafe shared compatibility directory'):
                self.installer.install(None, 'example/kernel-project', target)
            with self.assertRaisesRegex(ValueError, 'Unsafe shared compatibility directory'):
                with self.installer.launcher_lock(target):
                    self.fail('Symlink parent was locked')
        latest.assert_not_called()
        self.assertEqual(list(real.iterdir()), [])

    def test_shared_parent_rejects_symlink_ancestor(self):
        real = self.directory / 'unrelated'
        real.mkdir(mode=0o700)
        ancestor = self.directory / 'alias'
        ancestor.symlink_to(real, target_is_directory=True)
        parent = ancestor / 'k2-unlocked'
        with self.managed_workspace(parent) as (_, target):
            with self.assertRaisesRegex(ValueError, 'Unsafe shared compatibility directory'):
                with self.installer.launcher_lock(target):
                    self.fail('Symlink ancestor was locked')
        self.assertEqual(list(real.iterdir()), [])

    def test_shared_parent_retains_private_checker_workspace(self):
        parent = self.directory / 'k2-unlocked'
        parent.mkdir()
        parent.chmod(0o755)
        with self.managed_workspace(parent) as (owner, target):
            owner.mkdir()
            owner.chmod(0o755)
            with mock.patch.object(self.installer, 'latest_release') as latest:
                with self.assertRaisesRegex(ValueError, 'root-owned directory with permissions 0700'):
                    self.installer.install(None, 'example/kernel-project', target)
                with self.assertRaisesRegex(ValueError, 'Unsafe compatibility cleanup directory'):
                    with self.installer.launcher_lock(target):
                        self.fail('Nonprivate checker directory was locked')
            latest.assert_not_called()
            self.assertFalse(target.exists())
        self.assertEqual(stat.S_IMODE(parent.stat().st_mode), 0o755)

    def test_stock_cleanup_validates_layout_before_clearing_a_developer_handler(self):
        with mock.patch.object(sys, 'path', [str(ROOT / 'shared'), *sys.path]):
            workflow = load('shared_cleanup_workflow', 'shared_workflow.py')
        stock = {'partitions': {'fixture': 'layout'}, 'root': '/dev/mmcblk0p6'}
        values = {'boot_fastboot': 'run k2_compat_load k2_compat_boot'}
        restored = {'boot_fastboot': 'fastboot'}
        clear = mock.Mock(return_value=restored)
        boot = {'clear_saved_developer_boot': clear}
        with (mock.patch.object(workflow.storage, 'block_usage', return_value=({'mounted'}, {'held'})),
              mock.patch.object(workflow.storage, 'qualify_layout') as qualify,
              mock.patch.object(workflow.stock_workflow, 'idle') as idle):
            qualify.side_effect = ValueError('Running root and persistent normal pair do not match')
            with self.assertRaisesRegex(ValueError, 'Running root'):
                workflow.clear_consumed_developer_route(boot, 'config', stock, 'A', values)
            idle.assert_not_called()
            clear.assert_not_called()

            qualify.side_effect = None
            self.assertEqual(workflow.clear_consumed_developer_route(
                boot, 'config', stock, 'A', values), restored)
            qualify.assert_called_with(stock['partitions'], stock['partitions'], 'A',
                                       '/dev/mmcblk0p6', values, {'mounted'}, {'held'})
            idle.assert_not_called()
            clear.assert_called_once_with('A', 'A', command=workflow.stock_boot_command,
                                          config='config', runtime='/tmp')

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

    def test_release_launcher_installs_and_runs_from_the_one_script_layout(self):
        self.assertEqual({path.name for path in self.assets.iterdir()},
                         {'kernel-test.py', 'kernel-test.zip', 'kernel-test.zip.sha256'})
        owner = self.directory / 'kernel-test'
        owner.mkdir(mode=0o700)
        launcher = owner / 'kernel-test.py'
        launcher.write_text(stock_fixture((self.assets / launcher.name).read_text()))
        bundle = owner / 'bundle'
        archive = self.assets / 'kernel-test.zip'
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        command = [sys.executable, str(launcher), '--directory', str(bundle)]
        subprocess.run(command + ['--release', 'v-test', '--repository', 'example/kernel-project',
                                  '--archive', str(archive), '--sha256', digest], check=True, capture_output=True)
        result = subprocess.run(command + ['--info'], cwd=self.directory, check=True,
                                capture_output=True, text=True)
        self.assertIn('Bundle: v-test', result.stdout)
        manifest_before = (bundle / 'release.json').read_bytes()
        rerun = subprocess.run(command, cwd=self.directory, capture_output=True, text=True)
        self.assertEqual(rerun.returncode, 1)
        self.assertEqual(rerun.stdout, '')
        self.assertIn('A compatibility check is already installed', rerun.stderr)
        self.assertIn('complete --report or recovery first', rerun.stderr)
        self.assertEqual((bundle / 'release.json').read_bytes(), manifest_before)
        self.assertEqual({path.name for path in owner.iterdir()}, {'kernel-test.py', 'bundle'})
        self.assertFalse(list(bundle.rglob('*.pyc')))

    def prepare_bundle_inputs(self):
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
        trial_record = {'schema': 1, 'profile': 'shared-compatibility', 'bundle_layout': 1, 'kernel_release': version,
                        'kernel_sha256': digest, 'files': {rootfs_name: hashlib.sha256(rootfs).hexdigest()}}
        trial_manifest = trial / 'manifest.json'
        trial_manifest.write_text(json.dumps(trial_record))
        return kernel, trial, version, name, image, digest, rootfs_name, rootfs, manifest, path, trial_record, trial_manifest

    def test_guide_launcher_downloads_complete_qualified_report_bundle(self):
        kernel, trial, *_, record, manifest = self.prepare_bundle_inputs()
        record['splash'] = {'renderer_sha256': '1' * 64, 'artwork_sha256': '2' * 64}
        record['slot_evidence_source_sha256'] = '3' * 64
        manifest.write_text(json.dumps(record))
        assets = self.directory / 'guide-download'
        self.builder.build('compat-' + 'a' * 64, self.installer.DEFAULT_REPOSITORY, assets,
                           kernel=kernel, trial_rootfs=trial, trial_model='all')
        destination = self.directory / 'downloaded'
        received = []

        def fetch(url, target, limit):
            name = url.split('/')[-1]
            received.append(name)
            self.assertIn('/releases/download/v2.0.4/', url)
            shutil.copyfile(assets / name, target)

        with mock.patch.object(self.installer, 'latest_release', return_value='v2.0.4'), \
                mock.patch.object(self.installer, 'download', side_effect=fetch):
            release, _ = self.installer.install(None, self.installer.DEFAULT_REPOSITORY, destination)
        self.assertEqual(received, ['kernel-test.zip.sha256', 'kernel-test.zip'])
        self.assertTrue(release['workflow_qualified'])
        self.assertEqual((destination / 'baseline.py').read_bytes(), (ROOT / 'shared/baseline.py').read_bytes())
        for name in ('kernel-test', 'kernel_test.py', 'shared_workflow.py', 'rootfs.squashfs',
                     release['kernel']['filename']):
            self.assertTrue((destination / name).is_file(), name)
        self.assertIn('Hardware report only', (assets / 'kernel-test.py').read_text())
        self.assertFalse((destination / 'state').exists())

    def test_official_download_refreshes_optional_registry_without_changing_bundle(self):
        # Build and download the actual qualified ZIP; registry is a separate
        # official raw-origin fetch, not a manifest entry or release asset.
        kernel, trial, *_, record, trial_manifest = self.prepare_bundle_inputs()
        record['splash'] = {'renderer_sha256': '1' * 64, 'artwork_sha256': '2' * 64}
        record['slot_evidence_source_sha256'] = '3' * 64
        trial_manifest.write_text(json.dumps(record))
        assets = self.directory / 'official'
        repository = self.installer.DEFAULT_REPOSITORY
        self.builder.build('compat-' + 'b' * 64, repository, assets, kernel=kernel,
                           trial_rootfs=trial, trial_model='all')
        with zipfile.ZipFile(assets / 'kernel-test.zip') as bundle:
            self.assertNotIn('confirmed-hardware.json', bundle.namelist())
        owner = self.directory / 'owner'
        owner.mkdir(mode=0o700)
        destination = owner / 'bundle'
        sidecar = owner / self.installer.CONFIRMED_HARDWARE_SNAPSHOT
        raw = b'{"schema":1,"reports":[]}'  # Registry publication is independent of downloader.
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.geturl.return_value = self.installer.CONFIRMED_HARDWARE_URL
        response.read.return_value = raw
        def fetch(url, target, limit):
            self.assertIn('/releases/download/v2.0.4/', url)
            shutil.copyfile(assets / url.rsplit('/', 1)[-1], target)
        with mock.patch.object(self.installer, 'latest_release', return_value='v2.0.4'), \
                mock.patch.object(self.installer, 'download', side_effect=fetch) as download, \
                mock.patch.object(self.installer.urllib.request, 'urlopen', return_value=response) as request:
            manifest, _ = self.installer.install(None, repository, destination)
        self.assertEqual([call.args[0].rsplit('/', 1)[-1] for call in download.call_args_list],
                         ['kernel-test.zip.sha256', 'kernel-test.zip'])
        self.assertEqual(request.call_args.args[0].full_url, self.installer.CONFIRMED_HARDWARE_URL)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(stat.S_IMODE(sidecar.stat().st_mode), 0o600)
        registry = json.loads(sidecar.read_bytes())
        self.assertEqual(registry['registry'].encode(), raw)
        self.assertEqual(registry['manifest_sha256'], hashlib.sha256((destination / 'release.json').read_bytes()).hexdigest())
        self.assertEqual(registry['manifest_mtime_ns'], (destination / 'release.json').stat().st_mtime_ns)
        self.assertNotIn(self.installer.CONFIRMED_HARDWARE_SNAPSHOT, manifest['files'])
        with mock.patch.object(self.runner, 'PACKAGE', destination):
            self.assertEqual(self.runner.package_manifest(), manifest)
        # Existing cleanup owns only the extracted bundle; sidecar never
        # changes its whitelist or holds recovery files hostage.
        self.installer.cleanup_inventory(destination, manifest['files'])
        self.check_registry_refresh_failures(destination, registry, response, fetch)

    def check_registry_refresh_failures(self, destination, registry, response, fetch):
        sidecar = destination.parent / self.installer.CONFIRMED_HARDWARE_SNAPSHOT
        repository = self.installer.DEFAULT_REPOSITORY
        for failure in (OSError('offline'), ValueError('invalid response'), None):
            shutil.rmtree(destination)
            if not sidecar.exists():
                sidecar.write_text(json.dumps(registry)); sidecar.chmod(0o600)
            response.read.return_value = b'not-json'
            with mock.patch.object(self.installer, 'latest_release', return_value='v2.0.4'), \
                    mock.patch.object(self.installer, 'download', side_effect=fetch), \
                    mock.patch.object(self.installer.urllib.request, 'urlopen', return_value=response, side_effect=failure):
                self.installer.install(None, repository, destination)
            self.assertFalse(sidecar.exists(), 'a failed fetch retained an earlier snapshot')
            self.assertTrue((destination / 'kernel-test').is_file())
        # If the optional stale snapshot cannot be unlinked, setup must still
        # work and the old snapshot will not bind to this new installation.
        shutil.rmtree(destination)
        sidecar.write_text(json.dumps(registry)); sidecar.chmod(0o600)
        unlink = Path.unlink
        def failed_unlink(path, *args, **kwargs):
            if path == sidecar:
                raise OSError('optional snapshot cannot be removed')
            return unlink(path, *args, **kwargs)
        with mock.patch.object(self.installer, 'latest_release', return_value='v2.0.4'), \
                mock.patch.object(self.installer, 'download', side_effect=fetch), \
                mock.patch.object(Path, 'unlink', failed_unlink), \
                mock.patch.object(self.installer.urllib.request, 'urlopen', side_effect=AssertionError('network')):
            self.installer.install(None, repository, destination)
        self.assertNotEqual(registry['manifest_mtime_ns'], (destination / 'release.json').stat().st_mtime_ns)
        # Older published runtimes intentionally have no advisory backend.
        if (ROOT / 'compatibility-check/runtime/report_recommendation.py').is_file():
            with mock.patch.object(sys, 'path', [str(ROOT / 'shared'), *sys.path]):
                backend = load('report_recommendation_test_setup', 'report_recommendation.py')
            self.assertIsNone(backend.load_snapshot(destination))

    def test_offline_and_custom_setup_never_fetch_registry(self):
        owner = self.directory / 'offline-owner'
        owner.mkdir(mode=0o700)
        destination = owner / 'bundle'
        sidecar = owner / self.installer.CONFIRMED_HARDWARE_SNAPSHOT
        sidecar.write_text('{}'); sidecar.chmod(0o600)
        archive = self.assets / 'kernel-test.zip'
        with mock.patch.object(self.installer.urllib.request, 'urlopen', side_effect=AssertionError('network')):
            self.installer.install('v-test', 'example/kernel-project', destination,
                                   archive, hashlib.sha256(archive.read_bytes()).hexdigest())
        self.assertFalse(sidecar.exists())
        self.assertTrue((destination / 'kernel-test').is_file())

    def test_offline_release_verification_without_stock_commands(self):
        kernel, trial, *_, record, manifest = self.prepare_bundle_inputs()
        record['splash'] = {'renderer_sha256': '1' * 64, 'artwork_sha256': '2' * 64}
        record['slot_evidence_source_sha256'] = '3' * 64
        manifest.write_text(json.dumps(record))
        bundle = self.directory / 'offline'
        self.builder.build('v-test', self.installer.DEFAULT_REPOSITORY, bundle,
                           kernel=kernel, trial_rootfs=trial, trial_model='all')
        spec = importlib.util.spec_from_file_location('ci_bundle', ROOT / 'platform/build/build-artifacts.py')
        ci = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, 'path', list(sys.path)):
            spec.loader.exec_module(ci)
            ci.verify_compatibility_bundle(bundle, release='v-test')
            (bundle / 'kernel-test.zip').write_bytes(b'corrupt')
            with self.assertRaisesRegex(ValueError, 'checksum differs'):
                ci.verify_compatibility_bundle(bundle, release='v-test')

    def verify_unqualified_bundle(self, kernel, trial, name, image, digest, rootfs_name, rootfs, trial_record, trial_manifest):
        package = self.directory / 'shared'
        with self.assertRaisesRegex(ValueError, 'missing the compatibility splash'):
            self.builder.build('v-test', 'example/kernel-project', package, kernel=kernel, trial_rootfs=trial)
        trial_record['splash'] = {'renderer_sha256': '1' * 64, 'artwork_sha256': '2' * 64}
        trial_manifest.write_text(json.dumps(trial_record))
        with self.assertRaisesRegex(ValueError, 'missing the slot evidence writer'):
            self.builder.build('v-test', 'example/kernel-project', package, kernel=kernel, trial_rootfs=trial)
        trial_record['slot_evidence_source_sha256'] = '3' * 64
        trial_manifest.write_text(json.dumps(trial_record))
        self.builder.build('v-test', 'example/kernel-project', package, kernel=kernel, trial_rootfs=trial)
        target = self.directory / 'installed-shared'
        bundled = self.installer.unpack_bundle(package / 'kernel-test.zip', target,
                                               'v-test', 'example/kernel-project')
        self.assertEqual(bundled['kernel']['sha256'], digest)
        self.assertEqual(bundled['splash'], trial_record['splash'])
        self.assertEqual((target / name).read_bytes(), image)
        self.assertEqual((target / rootfs_name).read_bytes(), rootfs)
        for normal, inactive in (('A', 'B'), ('B', 'A')):
            staged = self.runner.shared_payloads(target, bundled, normal)
            self.assertEqual(set(staged), {'boot' + inactive, 'rootfs' + inactive})
            self.assertEqual(staged['boot' + inactive]['sha256'], digest)
        (target / rootfs_name).write_bytes(rootfs + b'x')
        with self.assertRaisesRegex(ValueError, 'checksum differs'):
            self.runner.shared_payloads(target, bundled, 'A')

    def check_versions(self, backend):
        stock = mock.Mock()
        with mock.patch.object(backend.stock_workflow, 'read_json', return_value={}), \
                mock.patch.object(backend.http.client, 'HTTPConnection') as connection:
            response = connection.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps({'result': {'status': {
                'mcu': {'mcu_version': 'v0.12.0'},
                'mcu nozzle_mcu': {'mcu_version': 'noz0_021_000'},
                'unrelated': {'mcu_version': 'private'},
            }}}).encode()
            self.assertEqual(backend.running_mcu_versions(self.directory),
                             {'mcu': 'v0.12.0', 'mcu nozzle_mcu': 'noz0_021_000'})
            response.status = 503
            self.assertEqual(backend.running_mcu_versions(self.directory), {})
        stock.read.side_effect = [json.dumps({'mcu0': {'version': 'mcu0_140_G32-mcu0_022_000',
                                                      'serial': 'private'}, 'noz0': {'version': 'private'}}),
                                  '{"main_cam":{"manufactory":"STD-8126V2","video_node":"private"}}']
        evidence = backend.stock_peripherals(stock)
        self.assertEqual(evidence['main_cam'], {'manufactory': 'STD-8126V2'})
        self.assertEqual(evidence['stock_mcu_versions'], {'mcu0': 'mcu0_140_G32-mcu0_022_000'})
        stock.read.side_effect = [OSError(), OSError()]
        self.assertEqual(backend.stock_peripherals(stock), {'stock_mcu_versions': {}})
        stock.read.side_effect = [json.dumps({
            'Motors': [{'version': 'mot0_022_C30-mot2_002_081', 'uuid': 'private'}],
            'Belts': {'private': {'app_ver': 'bet0_000_001'}},
            'RFIDs': [{'version': 'private'}], 'CFSs': [None]}), OSError()]
        self.assertEqual(backend.stock_rs485(stock), {
            'Motors': ['mot0_022_C30-mot2_002_081'], 'Belts': ['bet0_000_001']})
        self.assertEqual(backend.stock_rs485(stock), {})
        stock.command.assert_not_called()

    def check_qualified_inventory(self, backend):
        result = {'model': 'k2-plus', 'status': 'passed', 'checks': {}, 'reason': 'shared-kernel-startup-confirmed',
                  'connected_mcu_versions': {
            'mcu': 'qualified-7126', 'mcu nozzle_mcu': 'invalid/private'}}
        with mock.patch.object(backend.baseline.Stock, 'command', side_effect=[
                'model = F008', 'board = CR0123456', 'struct_ver = 0', '1.1.8.2']), \
                mock.patch.object(backend.baseline.Stock, 'paths', return_value=[]), \
                mock.patch.object(backend.baseline.Stock, 'read', side_effect=OSError), \
                mock.patch.object(backend.baseline, 'local_mcu_versions') as query:
            lines = []
            backend.show_report(result, output=lines.append)
        query.assert_not_called()
        self.assertIn('Main MCU (Klipper): qualified-7126', lines)
        old = dict(result, stock_mcu_versions={'noz0': 'noz0_021_000', 'serial': 'secret'},
                   main_cam={'manufactory': 'STD-9613V2', 'cur_version': '20240727V003', 'sn': 'secret'},
                   sub_cam={'manufactory': 'XWF-1080p6', 'cur_version': '/private/path'})
        summary = '\n'.join(backend.legacy_assessment(old))
        self.assertIn('Nozzle MCU (stock cache): noz0_021_000', summary)
        self.assertIn('STD-9613V2, 20240727V003', summary)
        self.assertIn('XWF-1080p6', summary)
        self.assertNotIn('secret', summary)
        self.assertNotIn('/private', summary)
        self.assertNotIn('invalid/private', str(lines))

    def assert_report_display(self, backend):
        self.check_versions(backend)
        self.check_qualified_inventory(backend)
        with mock.patch.object(backend.stock_workflow, 'trial_progress') as progress:
            backend.show_report({'status': 'failed', 'reason': 'missing-trial-evidence',
                                 'checks': {'staged': 'passed'}}, restored=True, color=True)
        report = '\n'.join(message.args[0] for message in progress.call_args_list)
        self.assertIn('\x1b[31mFAILED', report)
        self.assertIn('Test environment startup could not be confirmed. No startup logs were recorded.', report)
        self.assertIn('\x1b[32m✓ Test files staged and verified in the inactive slot (Passed)\x1b[0m', report)
        self.assertIn('\x1b[31m– Test environment started with a RAM workspace (Could not confirm)\x1b[0m', report)
        self.assertIn('\x1b[38;5;208m– K2 Unlocked kernel started (Unverified)\x1b[0m', report)
        self.assertIn('Touchscreen input verified (Not run)', report)
        self.assertIn('Inactive slot restored and verified.', report)

        self.assertIn('– Printer storage (UDISK) (Unverified)', report)

        self.check_archive_summary(backend)
        if hasattr(backend.shared_transaction, 'VERDICT_POLICY'):
            self.check_strict_verdict_archive(backend)
            self.check_stock_radio_inventory_completeness(backend)

    def check_report_routes(self, backend, result):
        result['trial_devices'] = backend.shared_transaction.trial_devices([
            'device=/private/4101000.usb/usb1/1-1/1-1:1.0 driver=uvcvideo modalias=usb:v1D6Cp0103',
            'device=/private/4200000.usb/usb2/2-1/2-1.2/2-1.2:1.0 driver=uvcvideo modalias=usb:v32E6p9221',
            'device=/private/i2c-2/2-005d driver=goodix modalias=i2c:gt911'])
        result['trial_inventory_stage'] = 'settled'
        result['last_checkpoint'] = 'ram-workspace'
        summary = backend.hardware_summary(result)
        self.assertIn('Trial usb:v1D6Cp0103 driver=uvcvideo at 4101000.usb/1', summary)
        self.assertTrue(any('Trial nozzle camera: 32e6:9221' in line for line in summary))
        self.assertIn('Trial i2c:gt911 driver=goodix at 2-005d', summary)
        self.assertNotIn('/private/', '\n'.join(summary))
        invite = summary[summary.index('--- End hardware report ---') + 1:]
        self.assertIn('Please submit a compatibility report on GitHub', '\n'.join(invite))
        self.assertIn('https://github.com/carmanspb/k2-unlocked/issues/new?template=printer_compatibility.yml', invite)
        self.assertTrue(any(line.startswith('Last startup checkpoint: ') for line in summary))

    def check_stock_radio_inventory_completeness(self, backend):
        radio = self.directory / 'radio-inventory'
        net = self.directory / 'net-inventory'
        radio.mkdir(); net.mkdir()
        stock = mock.Mock()
        stock.paths.side_effect = lambda path: [radio] if path == '/sys/bus/sdio/devices' else [net]
        result = {}
        backend.record_stock_radio_inventory(stock, [], [], result)
        self.assertEqual(result, {'stock_wlan0': 'absent', 'sdio_inventory_complete': True})
        (net / 'wlan0').mkdir()
        result = {}
        backend.record_stock_radio_inventory(stock, [], [], result)
        self.assertEqual(result['stock_wlan0'], 'present')
        (radio / 'mmc1:0001:1').mkdir()
        result = {}
        backend.record_stock_radio_inventory(stock, [], [], result)
        self.assertEqual(result, {})  # observed directory and saved inventory disagree

    def check_strict_verdict_archive(self, backend):
        request = {'slot': 'B', 'mode': 'compatibility-k2-plus',
                   'kernel_release': '6.18.66-k2unlocked-0.1.0', 'panel': 'st7701_9bit_spi_dc_480_800'}
        log = (b'K2 compatibility check booted\nmodel=k2-plus\nroot=/dev/mmcblk0p7\n'
               b'kernel=6.18.66-k2unlocked-0.1.0\nk2-panel-enabled=st7701_9bit_spi_dc_480_800\n'
               b'touchscreen=found\nphysical-touch-targets-result 5/5\nphysical-touch-targets-passed\n'
               b'screen-readback-valid=1\nudisk=mounted-read-only\n'
               b'chamber-usb=1d6c:0103 rev=0100 mode=h264-1080p15\n'
               b'uvc-capture-summary 30 frames 0 errors 2100 ms\nuvc-1080p-repeated-capture-passed\n'
               b'--- kernel log ---\nCompatibility startup checks completed.\n')
        for wifi, status in (('registered-down', 'passed'), ('module-load-failed', 'failed'),
                             ('firmware-unavailable', 'inconclusive'), ('no-radio', 'passed')):
            hardware = {'sdio': [], 'sdio_inventory_complete': True, 'stock_wlan0': 'absent'}
            identity = b'wifi-radio=ap6256\n' if wifi == 'registered-down' else b''
            result = backend.shared_transaction.assess(request, log + identity + f'wifi-check={wifi}\n'.encode(),
                                                       stock_restored=True, stock_hardware=hardware)
            result.update(stock_restored=True, kernel=request['kernel_release'])
            lines = []
            backend.show_report(result, output=lines.append)
            archive = backend.build_results_archive(self.directory, result, request['kernel_release'], '0123456789ABCD')
            with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
                saved = json.loads(bundle.read('result.json'))
                self.assertEqual(saved['status'], status)
                self.assertEqual(saved['verdict_policy'], backend.shared_transaction.VERDICT_POLICY)
                self.assertEqual(bundle.read('summary.txt').decode().splitlines(), lines)
                self.assertIn(f'Kernel compatibility result: {status.upper()}', lines)
                if wifi == 'no-radio':
                    self.assertEqual(saved['checks']['wifi_registration'], 'not-applicable')
                    self.assertTrue(any('Not applicable: no radio' in line for line in lines))

    def check_archive_summary(self, backend):
        for outcome, status, reason, line in (
                ('passed', 'passed', 'shared-kernel-startup-confirmed', '✓ Printer storage (UDISK) (Passed)'),
                ('failed', 'inconclusive', 'udisk-not-verified',
                 'X Printer storage (UDISK) (Failed)')):
            result = {'status': status, 'reason': reason, 'checks': {'udisk': outcome},
                      'udisk_mount': 'mounted-read-only-journal-recovery-required'}
            report = []
            backend.show_report(result, restored=True, output=report.append)
            self.assertEqual([item.strip() for item in report if 'storage' in item], [line])

            stock = mock.Mock()
            stock.command.side_effect = ['V1.1.6.1', 'struct_ver = 0', '[sst] board = CR0CN240319C13']
            stock.paths.return_value = []
            result['stock_hardware'] = backend.stock_hardware(stock)
            self.check_report_routes(backend, result)
            result['stock_hardware']['sdio'] = [
                {'modalias': 'sdio:c07vC8A1d0082', 'driver': 'aicwf_sdio', 'path': '/private/secret'},
                {'modalias': 'secret', 'driver': 'bad\nsecret'}]
            result['chamber_device'] = 'chamber-usb=1d6c:0103 rev=0100 mode=h264-1080p15'
            result['chamber_capture'] = 'uvc-capture-summary 30 frames 0 errors 2100 ms'
            legacy_log = (
                b'K2 compatibility check booted\n'
                b'udisk=mounted-read-only-journal-recovery-required\n'
                b'evidence-write-failed=shared-checkpoint exit=1 reason=journal\n'
                b'UDISK needs stock filesystem recovery: Structure needs cleaning\n'
                b'[    1.0] EXT4-fs (mmcblk0p9): mounted filesystem without journal\n'
            )
            with mock.patch.object(backend.shared_transaction, 'read_evidence', return_value=legacy_log):
                archive = backend.build_results_archive(self.directory, result, 'kernel-fixture', '0123456789ABCD')
            with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
                saved = json.loads(bundle.read('result.json'))
                self.assertEqual(saved['checks']['udisk'], outcome)
                self.assertNotIn('udisk_mount', saved)
                summary = bundle.read('summary.txt')
                self.assertIn(b'Stock structure: 0', summary)
                self.assertIn(b'1d6c:0103 rev=0100 mode=h264-1080p15', summary)
                self.assertIn(b'30 frames 0 errors 2100 ms', summary)
                self.assertIn(b'sdio:c07vC8A1d0082 (aicwf_sdio)', summary)
                self.assertNotIn(b'secret', summary)
                self.assertNotIn(b'0123456789ABCD', summary)
                self.assertEqual(saved['stock_hardware']['board'], 'CR0CN240319C13')
                self.assertEqual(saved['stock_hardware']['firmware'], 'V1.1.6.1')
                self.assertIn(line.encode(), bundle.read('summary.txt'))
                for name in ('startup.log', 'early-startup.log', 'device-tree-checkpoint.log'):
                    self.assertEqual(bundle.read(name), b'K2 compatibility check booted\n')


    def verify_qualified_bundle(self, kernel, trial, version):
        with self.assertRaisesRegex(ValueError, 'No supported stock boot profile'):
            self.builder.build('v-test', 'example/kernel-project', self.directory / 'pro',
                               kernel=kernel, trial_rootfs=trial, trial_model='k2',
                               recovery_url='https://example.invalid/recovery')
        pro = self.builder.build('v-test', 'example/kernel-project', self.directory / 'pro-only',
                                 kernel=kernel, trial_rootfs=trial, trial_model='k2-pro')
        self.assertEqual(pro['trial_models'], ['k2-pro'])
        artifacts = self.directory / 'artifacts'
        qualified = artifacts / f'compatibility-check-{version}'
        with mock.patch.object(self.builder, 'ARTIFACTS', artifacts):
            self.builder.build('v-test', 'example/kernel-project', kernel=kernel,
                               trial_rootfs=trial, trial_model='all')
        self.assertEqual({path.name for path in qualified.iterdir()},
                         {'kernel-test.py', 'kernel-test.zip', 'kernel-test.zip.sha256'})
        installed = self.directory / 'bundle'
        shared_bundle = self.installer.unpack_bundle(qualified / 'kernel-test.zip', installed,
                                                     'v-test', 'example/kernel-project')
        self.assertEqual((installed / 'device_tree.py').read_bytes(), (ROOT / 'shared/device_tree.py').read_bytes())
        self.assertEqual(shared_bundle['trial_kind'], 'shared-kernel-rootfs')
        self.assertEqual(shared_bundle['trial_models'], ['k2-plus', 'k2-pro'])
        self.assertEqual(shared_bundle['recovery_url'],
                         'https://github.com/example/kernel-project/blob/main/docs/user-guide/kernel-compatibility.md#recovery')
        self.assertEqual({name for name in shared_bundle['files'] if name.startswith('WARNING')},
                         {'WARNING.txt'})
        self.assertIn('BOTH inactive payloads', (installed / 'WARNING.txt').read_text())
        info = subprocess.run([str(installed / 'kernel-test'), '--info'],
                              check=True, capture_output=True, text=True).stdout
        self.assertIn('Kernel: ' + version, info)
        self.assertNotIn('Supported printers:', info)
        self.assertNotIn('Read the full warning', info)
        self.assertIn('Your current slot stays the default', info)
        self.assertIn('Warning:', info)
        self.assertNotIn('Python:', info)
        self.assertNotIn('backend', info)
        with mock.patch.object(self.runner, 'PACKAGE', installed), \
                mock.patch.object(sys, 'dont_write_bytecode', True), \
                mock.patch.object(sys, 'path', [str(installed), *sys.path]):
            backend = self.runner.workflow(shared_bundle)
        self.assertEqual(backend.PURPOSE, 'shared-kernel-compatibility-trial')
        self.assertTrue(callable(backend.report))
        self.assert_report_display(backend)
        return installed, shared_bundle, backend

    def check_qualified_snapshot(self, backend, bundle):
        package = self.directory / 'qualified'
        package.mkdir()
        (package / 'qualification.json').write_text(json.dumps({'moonraker_port': 7126}))
        manifest = dict(bundle, files={**bundle['files'], 'qualification.json': 'fixture'})
        inventory = backend.baseline
        with mock.patch.object(self.runner, 'PACKAGE', package), \
                mock.patch.object(sys, 'argv', ['kernel-test', '--start']), \
                mock.patch.object(self.runner, 'package_manifest', return_value=manifest), \
                mock.patch.object(self.runner, 'workflow', return_value=backend), \
                mock.patch.object(self.runner, 'load_baseline', return_value=inventory), \
                mock.patch.object(self.runner, 'checked_target', return_value='k2-plus'), \
                mock.patch.object(self.runner, 'check_bundle_preflight'), \
                mock.patch.object(self.runner, 'run_locked', return_value=0) as start, \
                mock.patch.object(inventory, 'support_snapshot', side_effect=lambda stock: stock.reported_versions()), \
                mock.patch.object(inventory, 'local_mcu_versions', return_value={'mcu': 'fixture'}) as query, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.runner.main(), 0)
        query.assert_called_once_with(7126)
        self.assertEqual(start.call_args.args[2], {'mcu': 'fixture'})

    def save_initial_assessment(self, backend, state, result):
        initial = {'model': 'F008', 'Main MCU (Klipper)': 'v1.2.3', 'Nozzle MCU (Klipper)': 'v4.5.6',
                   'CFS T1 (Klipper)': 'connected, firmware 1.5.3', 'Main MCU interface': '/dev/ttyS2'}
        backend.save_assessment(state, dict(initial, private='secret'))
        result['initial_assessment'] = backend.read_assessment(state)
        self.assertEqual(result['initial_assessment'], initial)
        self.check_assessment_replay(backend, result, initial)
        return initial

    def pin_report_fixture(self, backend, state):
        if hasattr(backend.shared_transaction, 'VERDICT_POLICY'):
            backend.transaction.save(state, 'shared-stock.json', {'pin_evidence': 'dt-gpio /panel reset-gpios=PE13\n'})
        return {'status': 'passed', 'reason': 'shared-kernel-startup-confirmed', 'stock_restored': True}

    def verify_result_archive(self, installed, backend, version):
        state = installed / 'state'
        state.mkdir(mode=0o700)
        backend.transaction.save(state, 'shared-stock.json', {})
        backend.discard_unstarted(state)
        self.assertFalse(state.exists())
        state.mkdir(mode=0o700)
        result = self.pin_report_fixture(backend, state)
        backend.transaction.save(state, 'shared-trial-result.json', result)
        initial = self.save_initial_assessment(backend, state, result)
        backend.discard_unstarted(state)
        self.assertTrue(state.exists())
        backend.transaction.save(state, 'shared-trial-request.json', {'slot': 'B', 'mode': 'compatibility-k2-plus'})
        flag = self.directory / 'rtc-flag'
        flag.write_text('0x0\n')
        boot = {'RTC_FLAG': flag, 'environment': mock.Mock(return_value={'snum': 'private'}),
                'environment_digest': mock.Mock(return_value='original')}
        original = {'normal_slot': 'A', 'environment_sha256': 'original'}
        backend.capture_boot_state(state, boot, None, original, '')
        flag.write_text('0x5f\n')
        backend.capture_boot_state(state, boot, None, original, '')
        boot['environment'].assert_called_once()
        serial = '0123456789ABCD'
        log = b'Kernel command line: wifi_mac=112233445566\n0123456789ABCD aa:bb:cc:dd:ee:ff\n'
        with mock.patch.object(backend.shared_transaction, 'read_evidence', return_value=log):
            archive = backend.save_results(installed, state, result, version, serial)
            self.assertEqual(backend.save_results(installed, state, result, version, serial), archive)
        self.assertEqual(archive.parent, self.directory / 'results')
        self.assertTrue(archive.name.startswith(f'compatibility-check-{version}-snABCD-'))
        with zipfile.ZipFile(archive) as bundle:
            self.check_archive_inventory(bundle, backend, initial)
            self.assertNotIn('initial_assessment', json.loads(bundle.read('result.json')))
            self.assertEqual(json.loads(bundle.read('boot-state-before-restore.json')), {
                'default_slot_before_trial': 'A', 'trial_slot': 'B', 'rtc_request': 'clear',
                'boot_environment': 'matches-stock', 'temporary_route_matches_request': False,
            })
            expected_summary = []
            backend.show_report(dict(result, kernel=version), output=expected_summary.append)
            self.assertEqual(bundle.read('summary.txt').decode().splitlines(), expected_summary)
            self.assertEqual(json.loads(bundle.read('result.json'))['kernel'], version)
            for identifier in (serial.encode(), b'aa:bb:cc:dd:ee:ff', b'112233445566'):
                for filename in ('startup.log', 'early-startup.log', 'device-tree-checkpoint.log'):
                    self.assertNotIn(identifier, bundle.read(filename))
        self.assertEqual(backend.read_saved_result(archive)['initial_assessment'], initial)
        return state, serial, archive

    def check_archive_inventory(self, bundle, backend, initial):
        expected_names = {
            'result.json', 'summary.txt', 'startup.log', 'early-startup.log', 'device-tree-checkpoint.log',
            'boot-state-before-restore.json', 'initial-hardware.json',
        }
        if hasattr(backend.shared_transaction, 'VERDICT_POLICY'):
            expected_names.add('stock-pin-evidence.txt')
            self.assertEqual(bundle.read('stock-pin-evidence.txt'), b'dt-gpio /panel reset-gpios=PE13\n')
        self.assertEqual(set(bundle.namelist()), expected_names)
        self.assertEqual(json.loads(bundle.read('initial-hardware.json')), initial)

    def check_assessment_replay(self, backend, result, initial):
        section = '\n'.join(backend.baseline.inventory_lines(initial))
        for outcome in ('Hardware report only', 'Installation stopped', 'Compatibility check stopped'):
            self.assertIn(section, backend.baseline.support_report(initial, outcome))
        with mock.patch.object(backend.baseline, 'support_snapshot', side_effect=AssertionError('re-scan')):
            for status in ('passed', 'failed', 'inconclusive'):
                report = '\n'.join(backend.hardware_summary(dict(result, status=status,
                                  checks={'mcu_versions': 'unknown'})))
                self.assertEqual(report.count(section), 1)
                self.assertEqual(report.count('Kernel compatibility result:'), 1)
                self.assertNotIn('Stock Klipper reported', report)
                self.assertNotIn('MCU', report.split('END KERNEL COMPATIBILITY')[0])
                self.assertNotIn('secret', report)

    def verify_archive_cleanup(self, installed, backend, version, serial, state, archive, shared_bundle):
        with self.assertRaisesRegex(ValueError, 'restoration must verify'):
            backend.save_results(installed, state, {'stock_restored': False}, version, serial)
        (state / 'pair-backup').mkdir()
        with self.assertRaisesRegex(ValueError, 'Recovery backups are still present'):
            backend.remove_finished_state(state)
        (state / 'pair-backup').rmdir()
        unknown = state / 'keep.txt'
        unknown.touch()
        with self.assertRaisesRegex(ValueError, 'Unexpected working file'):
            backend.remove_finished_state(state)
        self.assertTrue(unknown.exists())
        unknown.unlink()
        backend.remove_finished_state(state)
        self.assertFalse(state.exists())
        self.assertEqual(list(archive.parent.iterdir()), [archive])
        with mock.patch.dict(backend.report.__globals__, {'inputs': lambda _: (shared_bundle, 'k2-plus', '')}), \
                mock.patch.object(backend.stock_workflow, 'trial_progress') as progress:
            with self.assertRaisesRegex(ValueError, 'No compatibility check has started'):
                backend.report(installed, state)
            lifecycle = backend.prepare_bundle_cleanup(installed, shared_bundle, archive)
            self.assertEqual(backend.report(installed, state), 0)
        self.assertIn(str(archive), progress.call_args.args[0])
        self.assertIsNotNone(lifecycle)
        lifecycle['finish_cleanup'](installed.parent)
        self.assertFalse(installed.exists())
        self.assertTrue(archive.is_file())

    def test_kernel_bundle_preserves_the_versioned_boot_image(self):
        (kernel, trial, version, name, image, digest, rootfs_name, rootfs, manifest, path,
         trial_record, trial_manifest) = self.prepare_bundle_inputs()
        self.verify_unqualified_bundle(kernel, trial, name, image, digest, rootfs_name, rootfs,
                                       trial_record, trial_manifest)
        installed, shared_bundle, backend = self.verify_qualified_bundle(kernel, trial, version)
        self.check_qualified_snapshot(backend, shared_bundle)
        state, serial, archive = self.verify_result_archive(installed, backend, version)
        self.verify_archive_cleanup(installed, backend, version, serial, state, archive, shared_bundle)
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
        self.enterContext(mock.patch.object(self.runner, 'PACKAGE', ROOT / 'shared'))
        release = '6.18.66-k2unlocked-0.1.0'
        name = release + '.img'
        digest = 'f' * 64
        manifest = {'files': {name: digest},
                    'kernel': {'filename': name, 'release': release, 'sha256': digest,
                               'models': ['k2-plus', 'k2-pro']}}
        panel = 'lcm_id=st7701_9bit_mipi_tjc_480_800'
        for code, compatible, command, expected in (
            ('F008', b'allwinner,t113_i', '', 'k2-plus'),
            ('F008', b'allwinner,t113_i', 'lcm_id=unknown', None),
            ('F012', b'allwinner,t113_i', 'lcm_id=nv3049_mipi_tjc39_480_800', 'k2-pro'),
            ('F008', b'allwinner,t113_i', 'lcm_id=nv3049_mipi_tjc39_480_800', None),
            ('F008', b'allwinner,t113_i', 'lcm_id=st7701_9bit_spi_dc_480_800', 'k2-plus'),
            ('F012', b'allwinner,t113_i', 'lcm_id=st7701_9bit_spi_dc_480_800', None),
            ('F012', b'allwinner,t113_i', panel, 'k2-pro'),
            ('F021', b'allwinner,t113_i', '', None),
            ('F012', b'creality,k2pro', '', None),
            ('F008', b'allwinner,t113_i', panel, None),
            ('F012', b'creality,k2plus', panel, None),
            ('F012', b'allwinner,t113_i', panel + ' lcm_id=other', None),
        ):
            with self.subTest(code=code, compatible=compatible, command=command):
                stock = mock.Mock()
                stock.command.return_value = ('[sst] model = ' if code == 'F008' else 'model = ') + code
                stock.read.side_effect = lambda path, **kwargs: (
                    compatible + b'\0' if path == '/proc/device-tree/compatible'
                    else 'root=/dev/mmcblk0p6 ' + command)
                if expected:
                    self.assertEqual(self.runner.shared_preflight(manifest, stock), expected)
                else:
                    with self.assertRaises(ValueError):
                        self.runner.shared_preflight(manifest, stock)
                stock.command.assert_called_once_with(['/usr/bin/keybox', '-r', 'model'])

    def test_base_trial_rejects_kernel_missing_declared_tree(self):
        (self.directory / 'manifest.json').write_text(json.dumps({'device_trees': ['k2']}))
        with self.assertRaisesRegex(ValueError, 'base K2 device tree'):
            self.builder.kernel_models(self.directory, bytes(4096))

    def test_base_only_accepts_verified_factory_profiles(self):
        self.enterContext(mock.patch.object(self.runner, 'PACKAGE', ROOT / 'shared'))
        release = '6.18.66-k2unlocked-1.7.1'
        name = release + '.img'
        manifest = {'files': {name: 'f' * 64},
                    'kernel': {'filename': name, 'release': release, 'sha256': 'f' * 64,
                               'models': ['k2-plus', 'k2-pro', 'k2']}}
        st = 'lcm_id=st7701_9bit_mipi_tjc_480_800'
        nv = 'lcm_id=nv3049_mipi_tjc39_480_800'
        stock = mock.Mock()
        profile = dict(model='F021', board='CR0CN200400C10', struct_ver='0', version='1.1.8.3',
                       tree=b'allwinner,t113_i\0arm,sun8iw20p1\0', panel=st)
        stock.command.side_effect = lambda args: (values['version'] if args[-1] == 'version'
                                                  else args[-1] + ' = ' + values[args[-1]])
        stock.read.side_effect = lambda path, **kw: values['tree' if kw else 'panel']
        for structure, panel, version in product(('0', '1'), (st, nv), ('1.1.8.3', '1.1.8.8', '1.1.8.9')):
            values = dict(profile, struct_ver=structure, panel=panel, version=version)
            with self.subTest(structure=structure, panel=panel, version=version):
                self.assertEqual(self.runner.shared_preflight(manifest, stock), 'k2')
                self.installer.base_trial_profile(stock)
        for changes in (dict(struct_ver='2'), dict(board='unknown'), dict(tree=b'creality,k2pro\0'),
                        dict(model='F021\nmodel = F021'), dict(panel=st+' k2_compat_model=k2'),
                        dict(panel=''), dict(panel=st+' '+nv), dict(struct_ver='0\nstruct_ver = 1')):
            values = dict(profile, **changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.runner.shared_preflight(manifest, stock)
        older = ('1.1.7.0', '1.1.7.1', '1.1.8.2')
        for structure, panel, version in product(('0', '1'), (st, nv), older):
            values = dict(profile, struct_ver=structure, panel=panel, version=version)
            with self.subTest(structure=structure, panel=panel, version=version):
                with self.assertRaisesRegex(ValueError, 'requires Creality firmware version 1[.]1[.]8[.]3'):
                    self.installer.base_trial_profile(stock)

    def test_base_k2_collects_only_inventory_on_both_entry_points(self):
        self.enterContext(mock.patch.object(self.runner, 'PACKAGE', ROOT / 'shared'))
        module = self.runner.load_baseline()
        device = self.enterContext(mock.patch.object(module, 'Stock')).return_value
        device.command.side_effect = ['model = F021'] * 2
        manifest = {'files': {'baseline.py': 'fixture'}, 'kernel': {}}
        for action in ('--start', '--preflight'):
            with self.subTest(action=action), mock.patch.object(sys, 'argv', ['kernel-test', action]), \
                    mock.patch.object(self.runner, 'package_manifest', return_value=manifest), \
                    mock.patch.object(self.runner, 'load_baseline', return_value=module), \
                    mock.patch.object(module, 'support_snapshot', return_value={'model': 'F021'}), \
                    mock.patch.object(self.runner, 'require_stock_firmware') as stock, \
                    mock.patch.object(self.runner, 'check_bundle_preflight') as trial, \
                    mock.patch.object(self.runner, 'run_locked') as lock, \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(self.runner.main(), 0)
                stock.assert_called_once()
                trial.assert_not_called()
                lock.assert_not_called()
                self.assertIn('Hardware report only (base K2)', output.getvalue())
                self.assertIn('printer_compatibility.yml', output.getvalue())
                self.assertNotIn('Preflight passed', output.getvalue())

    def test_shared_trial_minimum_before_partition_checks(self):
        self.enterContext(mock.patch.object(self.runner, 'PACKAGE', ROOT / 'shared'))
        module = self.runner.load_baseline()
        self.enterContext(mock.patch.object(self.runner, 'load_baseline', return_value=module))
        stock = self.enterContext(mock.patch.object(module, 'Stock')).return_value
        for model, version, accepted in [('k2-plus', '1.1.5.2', False), ('k2-plus', 'V1.1.5.5', True),
                                         ('k2-pro', '1.1.7.9', False), ('k2-pro', '1.1.8.2', False), ('k2-pro', '1.1.8.3', True),
                                         ('k2-plus', 'unknown', False)]:
            with self.subTest(model=model, version=version), \
                    mock.patch.object(self.runner, 'shared_preflight', return_value=model):
                stock.command.return_value = version
                if accepted:
                    self.runner.check_bundle_preflight({})
                else:
                    with self.assertRaisesRegex(ValueError, 'firmware version'):
                        self.runner.check_bundle_preflight({})
                stock.command.assert_called_with(['fw_printenv', '-n', 'version'])

    def test_old_cfs_status_warning_uses_only_cached_cfs0_versions(self):
        self.enterContext(mock.patch.object(self.runner, 'PACKAGE', ROOT / 'shared'))
        module = self.runner.load_baseline()
        for version in ('cfs0_000_113', 'cfs0_050_G32-cfs0_000_122', 'cfs0_000_142', 'cfs6_000_113'):
            stock = mock.Mock()
            stock.read.return_value = json.dumps({'CFSs': [{'version': version}, {'version': 'private'}]})
            cache = module.stock_rs485(stock)
            self.assertEqual(cache, {'CFSs': [version]})
            message = module.cfs_warning({'CFSs (stock cache)': version})
            self.assertEqual(bool(message), version.startswith('cfs0') and not version.endswith('142'))

    def test_missing_inactive_slot_blocks_preflight_and_start_before_staging(self):
        manifest = {'files': {'baseline.py': 'fixture'}, 'kernel': {},
                    'trial_rootfs': 'rootfs.squashfs'}
        partitions = {
            f'mmcblk0p{number}': {
                'partition': str(number), 'start': str(number * 1000000),
                'size': str(size * 2048), 'dev': f'179:{number}', 'label': name,
            }
            for number, size, name in ((4, 16, 'bootA'), (6, 300, 'rootfsA'),
                                        (7, 300, 'rootfsB'))
        }
        baseline = SimpleNamespace(Stock=mock.Mock(), require_stock_version=mock.Mock(),
                                   support_snapshot=mock.Mock(return_value={'model': 'F008'}),
                                   support_report=mock.Mock(return_value='Copy for printer compatibility'),
                                   partition_inventory=mock.Mock(return_value=(partitions, [])))
        baseline.Stock.return_value.command.side_effect = ['model = F008', '1.1.5.5', '1.1.5.5'] * 2
        for action in ('--preflight', '--start'):
            with self.subTest(action=action), \
                    mock.patch.object(sys, 'argv', ['kernel-test', action]), \
                    mock.patch.object(sys, 'path', [str(ROOT / 'shared'), *sys.path]), \
                    mock.patch.object(self.runner, 'package_manifest', return_value=manifest), \
                    mock.patch.object(self.runner, 'load_baseline', return_value=baseline), \
                    mock.patch.object(self.runner, 'shared_preflight', return_value='k2-plus'), \
                    mock.patch.object(self.runner, 'workflow') as workflow, \
                    contextlib.redirect_stderr(io.StringIO()) as errors, \
                    self.assertRaises(SystemExit) as stopped:
                self.runner.main()
            self.assertEqual(stopped.exception.code, 1)
            self.assertIn('Missing partitions: bootB', errors.getvalue())
            baseline.support_report.assert_called_once_with({'model': 'F008'}, 'Compatibility check stopped', mock.ANY)
            baseline.support_report.reset_mock()
            workflow.assert_not_called()

    def test_latest_selects_only_stable_published_test_bundles(self):
        assets = [{'name': name, 'state': 'uploaded'} for name in
                  ('kernel-test.py', 'kernel-test.zip', 'kernel-test.zip.sha256')]
        releases = [
            dict(tag_name='compatibility-v0.2.0', published_at='2026-03-01T00:00:00Z', draft=False,
                 prerelease=False, assets=[]),
            dict(tag_name='compatibility-v0.2.0-alpha.1', published_at='2026-02-01T00:00:00Z', draft=False,
                 prerelease=True, assets=assets),
            dict(tag_name='compatibility-v0.2.0-beta.1', published_at='2026-03-01T00:00:00Z', draft=False,
                 prerelease=False, assets=assets),
            dict(tag_name='compatibility-v0.3.0', published_at='2026-04-01T00:00:00Z', draft=True,
                 prerelease=False, assets=assets),
            dict(tag_name='compatibility-v0.1.0', published_at='2026-01-01T00:00:00Z', draft=False,
                 prerelease=False, assets=assets),
        ]
        url = 'https://api.github.com/repos/example/kernel-project/releases?per_page=100'
        with mock.patch.object(self.installer.urllib.request, 'urlopen') as network:
            response = network.return_value.__enter__.return_value
            response.geturl.return_value = url
            response.read.return_value = json.dumps(releases).encode()
            self.assertEqual(self.installer.latest_release('example/kernel-project'), 'compatibility-v0.1.0')
            self.assertEqual(network.call_args.args[0].full_url, url)
            platform = dict(tag_name='v1.0.0', published_at='2026-05-01T00:00:00Z',
                              draft=False, prerelease=False, assets=assets)
            response.read.return_value = json.dumps(releases + [platform]).encode()
            self.assertEqual(self.installer.latest_release('example/kernel-project'), 'v1.0.0')
            response.read.return_value = json.dumps([platform]).encode()
            self.assertEqual(self.installer.latest_release('example/kernel-project'), 'v1.0.0')
            response.read.return_value = json.dumps(releases[:-1]).encode()
            with self.assertRaisesRegex(ValueError, 'No stable published GitHub release'):
                self.installer.latest_release('example/kernel-project')

    def test_exact_prerelease_download_uses_the_requested_tag(self):
        repository = 'example/kernel-project'
        tag = 'v0.2.0-beta.1'
        assets = self.directory / 'prerelease'
        self.builder.build(tag, repository, assets)

        def download(url, path, _limit):
            shutil.copyfile(assets / url.rsplit('/', 1)[-1], path)

        with (mock.patch.object(self.installer, 'latest_release') as latest,
              mock.patch.object(self.installer, 'download', side_effect=download) as fetch):
            manifest, _ = self.installer.install(tag, repository, self.directory / 'selected')
        latest.assert_not_called()
        self.assertEqual(manifest['release'], tag)
        base = f'https://github.com/{repository}/releases/download/{tag}/'
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         [base + 'kernel-test.zip.sha256', base + 'kernel-test.zip'])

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
        command = ['python3', '-B', '-c', stock_fixture((ROOT / 'compatibility-check/installer/install.py').read_text()),
                   '--release', 'v-test', '--repository', 'example/kernel-project',
                   '--archive', '-', '--sha256', digest, '--directory', str(target)]
        result = subprocess.run(command, input=archive, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        check = subprocess.run([str(target / 'kernel-test'), '--info'], capture_output=True)
        self.assertEqual(check.returncode, 0, check.stderr.decode())
        self.assertIn(b'setup only', check.stdout)
        self.assertFalse((target / 'state').exists())

    def test_short_bootstrap_reads_installer_then_preserves_archive_stdin(self):
        source = stock_fixture((ROOT / 'compatibility-check/installer/install.py').read_text()).encode()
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

    def test_retired_workflows_cannot_start_or_restore(self):
        for kind in ('kernel-only', 'kernel-rootfs', 'stock-pair-control'):
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'no qualified shared'):
                self.runner.workflow({'trial_kind': kind, 'workflow_qualified': True})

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

    def test_version_independent_launcher_installs_same_zip_at_two_platform_versions(self):
        folder = self.directory / 'compatibility'
        identity = 'compat-' + 'a' * 64
        self.builder.build(identity, 'example/kernel-project', folder)
        archive = folder / 'kernel-test.zip'
        sha = hashlib.sha256(archive.read_bytes()).hexdigest()
        launcher = folder / 'kernel-test.py'
        launcher.write_text(stock_fixture(launcher.read_text()))
        for tag in ('v1.0.0', 'v1.1.0'):
            target = self.directory / tag
            subprocess.run([sys.executable, folder / 'kernel-test.py', '--release', tag,
                            '--repository', 'example/kernel-project', '--archive', archive,
                            '--sha256', sha, '--directory', target], check=True, capture_output=True)
            self.assertEqual(json.loads((target / 'release.json').read_text())['release'], identity)
        with mock.patch.object(self.installer, 'download', side_effect=lambda url, target, limit:
                               shutil.copyfile(folder / url.rsplit('/', 1)[1], target)):
            actual, _ = self.installer.install('v1.1.0', 'example/kernel-project', self.directory / 'remote')
        self.assertEqual(actual['release'], identity)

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
        engine = SimpleNamespace(check_logging_parent=mock.Mock(), discard_unstarted=mock.Mock(),
                                 preflight=mock.Mock(return_value={'safe_to_trial': False}),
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
        engine = SimpleNamespace(check_logging_parent=mock.Mock(), discard_unstarted=mock.Mock(),
                                 preflight=mock.Mock(return_value=baseline), start=mock.Mock())
        manifest = {'release': 'v-test', 'recovery_url': 'https://example.invalid/recovery'}
        with mock.patch('builtins.input', return_value='yes'), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.runner.start(manifest, engine), 0)
        engine.start.assert_not_called()
        self.assertFalse((package / 'state/consent.json').exists())

    def test_acknowledgment_requires_exact_line(self):
        package = self.unpack()
        self.runner.PACKAGE = package
        baseline = {'safe_to_trial': True, 'model': 'Synthetic K2', 'serial_number': '<DEVICE_SERIAL>',
                    'mac_address': '02:00:00:00:00:01', 'kernel_build': 'synthetic-build'}
        engine = SimpleNamespace(check_logging_parent=mock.Mock(), discard_unstarted=mock.Mock(),
                                 preflight=mock.Mock(return_value=baseline), start=mock.Mock())
        manifest = {'release': 'v-test', 'recovery_url': 'https://example.invalid/recovery'}
        phrase = 'I ACCEPT THE RISKS, INCLUDING POTENTIAL DAMAGE'
        with mock.patch('builtins.input', return_value=' ' + phrase), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.runner.start(manifest, engine), 0)
        engine.start.assert_not_called()
        self.assertFalse((package / 'state/consent.json').exists())

    def test_trial_summary_identifies_slots_and_image_sizes(self):
        package = self.unpack()
        self.runner.PACKAGE = package
        (package / 'test.img').write_bytes(b'x' * 1024 * 1024)
        (package / 'rootfs.squashfs').write_bytes(b'y' * 2 * 1024 * 1024)
        manifest = {'kernel': {'filename': 'test.img'}, 'trial_rootfs': 'rootfs.squashfs'}
        for normal, target in (('A', 'B'), ('B', 'A')):
            engine = SimpleNamespace(check_logging_parent=mock.Mock(), discard_unstarted=mock.Mock(),
                                     preflight=mock.Mock(return_value={'safe_to_trial': True,
                                                                       'normal_slot': normal}))
            output = io.StringIO()
            with mock.patch.object(self.runner, 'show_warning', return_value=('', 600)), \
                    mock.patch('builtins.input', return_value=''), contextlib.redirect_stdout(output):
                self.assertEqual(self.runner.start(manifest, engine), 0)
            self.assertIn(f'Current/default slot: {normal}. Test slot: {target}.', output.getvalue())
            self.assertIn('test.img (1.0 MiB)', output.getvalue())
            self.assertIn('rootfs.squashfs (2.0 MiB)', output.getvalue())
            (package / 'state').rmdir()

    def test_interrupt_at_shared_acknowledgment_allows_retry(self):
        package = self.unpack()
        self.runner.PACKAGE = package
        baseline = {'safe_to_trial': True, 'model': 'Synthetic K2', 'serial_number': '<DEVICE_SERIAL>',
                    'mac_address': '02:00:00:00:00:01', 'kernel_build': 'synthetic-build'}
        engine = SimpleNamespace(check_logging_parent=mock.Mock(), preflight=mock.Mock(return_value=baseline),
                                 discard_unstarted=lambda state: state.rmdir() if state.exists() else None,
                                 start=mock.Mock(return_value=0))
        manifest = {'release': 'v-test', 'recovery_url': 'https://example.invalid/recovery',
                    'trial_kind': 'shared-kernel-rootfs'}
        with mock.patch('builtins.input', side_effect=KeyboardInterrupt), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.runner.start(manifest, engine), 130)
        self.assertFalse((package / 'state').exists())
        engine.start.assert_not_called()
        with mock.patch('builtins.input', return_value='I ACCEPT THE RISKS, INCLUDING POTENTIAL DAMAGE'), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.runner.start(manifest, engine), 0)

    def test_consent_is_bound_to_machine_build_and_warning(self):
        package = self.unpack()
        self.runner.PACKAGE = package
        # Synthetic identifiers, unrelated to a printer or account.
        baseline = {'safe_to_trial': True, 'model': 'Synthetic K2', 'serial_number': '<DEVICE_SERIAL>',
                    'mac_address': '02:00:00:00:00:01', 'kernel_build': 'synthetic-build'}
        engine = SimpleNamespace(check_logging_parent=mock.Mock(), discard_unstarted=mock.Mock(),
                                 preflight=mock.Mock(return_value=baseline), start=mock.Mock(return_value=0))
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
        engine = SimpleNamespace(check_logging_parent=mock.Mock(), discard_unstarted=mock.Mock(),
                                 preflight=mock.Mock(return_value=baseline), start=mock.Mock(return_value=0))
        manifest = {'release': 'v-test', 'recovery_url': 'https://example.invalid/recovery', 'recovery_wait_seconds': 600}
        output = io.StringIO()
        with mock.patch('builtins.input', return_value='I ACCEPT THE RISKS, INCLUDING POTENTIAL DAMAGE'), contextlib.redirect_stdout(output):
            self.assertEqual(self.runner.start(manifest, engine), 0)
        self.assertIn('wait 10 minutes', output.getvalue())
        self.assertEqual(json.loads((package / 'state/consent.json').read_text())['recovery_wait_seconds'], 600)

    def test_unsupported_wait_never_authorizes_trial(self):
        package = self.unpack()
        self.runner.PACKAGE = package
        baseline = {'safe_to_trial': True, 'model': 'Synthetic K2', 'serial_number': '<DEVICE_SERIAL>',
                    'mac_address': '02:00:00:00:00:01', 'kernel_build': 'synthetic-build'}
        engine = SimpleNamespace(check_logging_parent=mock.Mock(), discard_unstarted=mock.Mock(),
                                 preflight=mock.Mock(return_value=baseline), start=mock.Mock())
        manifest = {'release': 'v-test', 'recovery_url': 'https://example.invalid/recovery', 'recovery_wait_seconds': 900}
        with mock.patch('builtins.input') as acknowledge, self.assertRaises(ValueError):
            self.runner.start(manifest, engine)
        acknowledge.assert_not_called()
        engine.start.assert_not_called()


if __name__ == '__main__':
    unittest.main()
