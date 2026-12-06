# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise candidate reuse and verification without building on the runner."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / 'platform/build/build-artifacts.py'
SPEC = importlib.util.spec_from_file_location('platform_ci', SCRIPT)
ci = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ci)


class CandidateReuse(unittest.TestCase):
    def test_kernel_inputs_include_boot_image_packer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared = root / 'shared'
            shared.mkdir()
            packer = shared / 'boot_image.py'
            packer.write_text('# first packer\n')

            def git(*args):
                subprocess.run(['git', *args], cwd=root, check=True, capture_output=True)

            git('init', '-q')
            git('add', 'shared/boot_image.py')
            with patch.object(ci, 'ROOT', root):
                original = ci.fingerprint('kernel')
                packer.write_text('# updated packer\n')
                self.assertNotEqual(ci.fingerprint('kernel'), original)

    def test_uses_only_exact_candidate_inputs_and_preserves_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'kernel/artifacts'
            source = root / 'candidate'
            name = 'kernel/artifacts/shared/kernel.img'
            image = source / name
            image.parent.mkdir(parents=True)
            image.write_bytes(b'verified kernel')
            record = {'input_sha256': 'expected', 'files': {name: ci.digest(image)}, 'source_revision': 'develop-sha'}
            ci.write_json(source / 'build-index.json', {'artifacts': {'kernel': record}})
            with patch.multiple(ci, ROOT=root, CANDIDATE=source, KERNEL=target):
                self.assertFalse(ci.reuse_candidate('kernel', 'changed'))
                self.assertFalse(target.exists())
                self.assertTrue(ci.reuse_candidate('kernel', 'expected'))
                self.assertEqual(ci.read_json(target / 'ci-provenance.json'), record)
                self.assertEqual((root / name).read_bytes(), b'verified kernel')

    def test_corrupt_candidate_does_not_copy_any_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'kernel/artifacts'
            source = root / 'candidate'
            name = 'kernel/artifacts/shared/kernel.img'
            image = source / name
            image.parent.mkdir(parents=True)
            image.write_bytes(b'corrupt kernel')
            record = {'input_sha256': 'expected', 'files': {name: 'wrong'}, 'source_revision': 'develop-sha'}
            ci.write_json(source / 'build-index.json', {'artifacts': {'kernel': record}})
            with patch.multiple(ci, ROOT=root, CANDIDATE=source, KERNEL=target):
                with self.assertRaisesRegex(ValueError, 'failed verification'):
                    ci.reuse_candidate('kernel', 'expected')
                self.assertFalse(target.exists())

    def test_export_identity_does_not_require_git(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(ci, 'ROOT', Path(directory)):
            self.assertEqual(ci.build_identity(), {'source_revision': None, 'build_label': 'exported'})


class StageFingerprints(unittest.TestCase):
    def test_services_changes_only_platform_key(self):
        with patch.multiple(ci, git=lambda *_: '', release_version=lambda: '1.0.0',
                            host_identity=lambda: {'distribution': 'test'}):
            with patch.object(ci, 'service_digest', return_value='first'):
                kernel = ci.fingerprint('kernel')
                alpine = ci.fingerprint('alpine')
                with patch.object(ci, 'read_json', return_value={'files': {}}):
                    platform = ci.fingerprint('platform')
            with patch.object(ci, 'service_digest', return_value='second'):
                self.assertEqual(kernel, ci.fingerprint('kernel'))
                self.assertEqual(alpine, ci.fingerprint('alpine'))
                with patch.object(ci, 'read_json', return_value={'files': {}}):
                    self.assertNotEqual(platform, ci.fingerprint('platform'))

    def test_release_version_override_changes_rootfs_key_but_not_kernel_key(self):
        with patch.multiple(ci, git=lambda *_: '', host_identity=lambda: {'distribution': 'test'}):
            with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='2.0.0-beta.1'):
                kernel = ci.fingerprint('kernel')
                alpine = ci.fingerprint('alpine')
                self.assertEqual(ci.artifact_root().name, '2.0.0-beta.1')
            with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='2.0.0'):
                self.assertEqual(kernel, ci.fingerprint('kernel'))
                self.assertNotEqual(alpine, ci.fingerprint('alpine'))

    def test_release_version_override_accepts_supported_versions(self):
        for version in ('2.1.0', '2.1.0-alpha.1', '2.1.0-beta.2', '2.1.0-rc.3'):
            with self.subTest(version=version), patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION=version):
                self.assertEqual(ci.release_version(), version)
        with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='../2.1.0'):
            with self.assertRaisesRegex(ValueError, 'Expected a Platform version'):
                ci.release_version()

    def test_kernel_is_not_a_linux_base_parent(self):
        self.assertNotIn('kernel', ci.PARENTS['linux-base'])
        self.assertEqual(ci.PARENTS['developer-boot'], ('platform', 'kernel'))
        self.assertEqual(ci.PARENTS['compatibility-rootfs'], ('kernel', 'diagnostic-userspace'))

    def test_embedded_boot_selection_invalidates_bundle_not_kernel(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            helper = root / 'platform/update/boot-selection'
            helper.parent.mkdir(parents=True)
            helper.write_text('# first helper\n')
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            subprocess.run(['git', 'add', 'platform/update/boot-selection'], cwd=root, check=True)
            with patch.multiple(ci, ROOT=root, release_version=lambda: '1.0.0',
                                read_json=lambda _: {'files': {}}):
                original = ci.fingerprint('compatibility-bundle')
                kernel = ci.fingerprint('kernel')
                helper.write_text('# second helper\n')
                self.assertNotEqual(original, ci.fingerprint('compatibility-bundle'))
                self.assertEqual(kernel, ci.fingerprint('kernel'))

    def test_parent_output_change_invalidates_child(self):
        with patch.multiple(ci, git=lambda *_: '', release_version=lambda: '1.0.0',
                            host_identity=lambda: {'distribution': 'test'}):
            with patch.object(ci, 'read_json', return_value={'files': {'rootfs': 'first'}}):
                first = ci.fingerprint('linux-base')
            with patch.object(ci, 'read_json', return_value={'files': {'rootfs': 'second'}}):
                self.assertNotEqual(first, ci.fingerprint('linux-base'))


class ExtendedVerification(unittest.TestCase):
    def test_developer_artifact_checks_layout_and_embedded_checksums(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'developer.zip'
            files = {'boot.img': b'boot', 'rootfs.ext4': b'image'}
            manifest = {'layout': 'squashfs-overlay',
                        'files': {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}}
            with zipfile.ZipFile(archive, 'w') as output:
                output.writestr('manifest.json', json.dumps(manifest))
                for name, data in files.items():
                    output.writestr(name, data)
            ci.verify_developer_boot(archive, True)
            with self.assertRaisesRegex(ValueError, 'filesystem layout'):
                ci.verify_developer_boot(archive, False)
            manifest['files']['boot.img'] = 'wrong'
            with zipfile.ZipFile(archive, 'w') as output:
                output.writestr('manifest.json', json.dumps(manifest))
                for name, data in files.items():
                    output.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'boot.img checksum'):
                ci.verify_developer_boot(archive, True)

    def test_force_refuses_to_overwrite_existing_local_artifacts(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(ci, 'fingerprint', return_value='key'):
            with patch.object(ci, 'location', return_value=Path(directory)):
                with self.assertRaisesRegex(ValueError, 'Move existing kernel outputs aside'):
                    ci.ensure('kernel', force=True)


class DeveloperBootCommands(unittest.TestCase):
    def test_both_variants_use_the_builder_option_contract(self):
        kernel = Path('kernel-directory')
        with patch.multiple(ci, kernel_directory=lambda: kernel, service_digest=lambda _: 'digest'):
            with patch.object(ci.subprocess, 'run') as run:
                ci.build('developer-boot')
        commands = [call.args[0] for call in run.call_args_list]
        base = [ci.sys.executable, 'platform/build/build-developer-boot.py',
                '--kernel', kernel, '--services-package', ci.SERVICES_PACKAGE]
        self.assertEqual(commands[1], base)
        self.assertEqual(commands[3][:-1], [*base, '--squashfs', '--cc'])
        self.assertTrue(str(commands[3][-1]).endswith('arm-buildroot-linux-musleabihf-gcc'))


class ReleaseDependency(unittest.TestCase):
    def test_prerelease_dependency_only_for_prerelease_platform(self):
        checksum = 'a' * 64
        index = {'schema': 2, 'platform_services': {'channel': 'release', 'published_at': '2026-01-01',
                                                    'prerelease': True, 'sha256': checksum,
                                                    'asset_digest': 'sha256:' + checksum}}
        ci.validate_release_dependency(index, '0.1.0-alpha.1')
        with self.assertRaisesRegex(ValueError, 'Stable Platform releases'):
            ci.validate_release_dependency(index, '0.1.0')
        index['platform_services']['prerelease'] = False
        ci.validate_release_dependency(index, '0.1.0')
        index['platform_services']['channel'] = 'development'
        with self.assertRaisesRegex(ValueError, 'published Platform Services'):
            ci.validate_release_dependency(index, '0.1.0-alpha.1')


    def test_release_exports_only_platform_archive_and_compatibility_downloads(self):
        version = '0.1.0-alpha.1'
        checksum = 'a' * 64
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source'
            source.mkdir()
            destination = Path(directory) / 'release'
            index = {'schema': 2, 'source_revision': 'revision', 'platform_version': version,
                     'platform_services': {'channel': 'release', 'published_at': '2026-01-01',
                                           'prerelease': True, 'sha256': checksum,
                                           'asset_digest': 'sha256:' + checksum}, 'artifacts': {}}
            for stage in ci.STAGES:
                base = f'platform/artifacts/{version}/{stage}'
                names = ['rootfs.tar', 'manifest.json'] if stage == 'platform' else ['fixture']
                if stage == 'kernel':
                    base, names = 'kernel/artifacts/shared', ['shared.img', 'modules.tar', 'kernel.config', 'manifest.json']
                elif stage == 'compatibility-bundle':
                    names = ci.COMPATIBILITY_ASSETS
                elif stage == 'developer-boot':
                    names = [f'k2-linux-base-trial-{version}.zip', f'k2-linux-base-trial-squashfs-{version}.zip']
                files = {}
                for name in names:
                    path = source / base / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps({'platform_version': version, 'platform_services_sha256': checksum}))
                    files[path.relative_to(source).as_posix()] = ci.digest(path)
                index['artifacts'][stage] = {'files': files}
            (source / 'build-index.json').write_text(json.dumps(index))
            with (patch.multiple(ci, release_version=lambda: version, git=lambda *_: 'revision'),
                  patch.object(ci, 'verify_compatibility_bundle') as verify_bundle):
                ci.release_assets(source, destination)
                verify_bundle.assert_called_once_with(source / f'platform/artifacts/{version}/compatibility-bundle')
                del index['artifacts']['compatibility-bundle']['files'][f'platform/artifacts/{version}/compatibility-bundle/kernel-test.py']
                (source / 'build-index.json').write_text(json.dumps(index))
                with self.assertRaisesRegex(ValueError, 'release files missing from the build index'):
                    ci.release_assets(source, Path(directory) / 'incomplete')
            self.assertEqual({path.name for path in destination.iterdir()},
                             {'rootfs.tar', 'kernel-test.py', 'kernel-test.zip', 'kernel-test.zip.sha256'})
