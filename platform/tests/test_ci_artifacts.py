# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise candidate reuse and verification without building on the runner."""
import importlib.util
import io
import tarfile
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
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
    def test_release_version_override_changes_rootfs_key_but_not_kernel_key(self):
        with patch.multiple(ci, git=lambda *_: '', host_identity=lambda: {'distribution': 'test'}):
            with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='2.0.0-beta.1'):
                kernel = ci.fingerprint('kernel')
                alpine = ci.fingerprint('alpine')
                self.assertEqual(ci.artifact_root().name, '2.0.0-beta.1')
            with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='2.0.0'):
                self.assertEqual(kernel, ci.fingerprint('kernel'))
                self.assertNotEqual(alpine, ci.fingerprint('alpine'))

    def test_platform_version_does_not_invalidate_compatibility_or_change_cache_location(self):
        with patch.multiple(ci, git=lambda *_: '', read_json=lambda _: {'files': {}}):
            for stage in ('diagnostic-userspace', 'compatibility-rootfs', 'compatibility-bundle'):
                with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='1.0.0'):
                    key, path = ci.fingerprint(stage), ci.location(stage)
                with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='2.0.0'):
                    self.assertEqual((ci.fingerprint(stage), ci.location(stage)), (key, path))

    def test_release_version_override_accepts_supported_versions(self):
        for version in ('2.1.0', '2.1.0-alpha.1', '2.1.0-beta.2', '2.1.0-rc.3'):
            with self.subTest(version=version), patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION=version):
                self.assertEqual(ci.release_version(), version)
        with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='../2.1.0'):
            with self.assertRaisesRegex(ValueError, 'Expected a Platform version'):
                ci.release_version()

    def test_kernel_is_not_a_linux_base_parent(self):
        self.assertNotIn('kernel', ci.PARENTS['linux-base'])
        self.assertNotIn('developer-boot', ci.STAGES)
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
        with (patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='1.0.0'),
              patch.multiple(ci, git=lambda *_: '', host_identity=lambda: {'distribution': 'test'})):
            with patch.object(ci, 'read_json', return_value={'files': {'rootfs': 'first'}}):
                first = ci.fingerprint('linux-base')
            with patch.object(ci, 'read_json', return_value={'files': {'rootfs': 'second'}}):
                self.assertNotEqual(first, ci.fingerprint('linux-base'))


class ExtendedVerification(unittest.TestCase):
    def test_force_refuses_to_overwrite_existing_local_artifacts(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(ci, 'fingerprint', return_value='key'):
            with patch.object(ci, 'location', return_value=Path(directory)):
                with self.assertRaisesRegex(ValueError, 'Move existing kernel outputs aside'):
                    ci.ensure('kernel', force=True)

    def test_forced_layer_build_bypasses_candidate_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'fresh-layer'
            with (patch.object(ci, 'fingerprint', return_value='key'),
                  patch.object(ci, 'location', return_value=path),
                  patch.object(ci, 'receipt', return_value=path / 'ci-provenance.json'),
                  patch.object(ci, 'reuse_candidate') as reuse,
                  patch.object(ci, 'build') as build,
                  patch.object(ci, 'outputs', return_value=[]),
                  patch.object(ci, 'write_json') as write,
                  patch.object(ci, 'git', return_value='source')):
                ci.ensure('kernel', force=True)
                reuse.assert_not_called()
                build.assert_called_once_with('kernel')
                self.assertEqual(write.call_args.args[1]['source_revision'], 'source')


def write_rootfs_fixture(path, data):
    with tarfile.open(path, 'w') as archive:
        entry = tarfile.TarInfo('usr/lib/os-release')
        entry.size = len(data)
        archive.addfile(entry, io.BytesIO(data))


def write_release_fixture(path, version):
    if path.name == 'rootfs.tar':
        write_rootfs_fixture(path, f'ID=alpine\nK2_PLATFORM_VERSION="{version}"\n'.encode())
    else:
        path.write_text(json.dumps({'platform_version': version}))


class ReleaseAssets(unittest.TestCase):
    def test_release_rejects_missing_platform_version_in_rootfs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'rootfs.tar'
            data = b'ID=alpine\nVERSION_ID=3.24.4\n'
            write_rootfs_fixture(path, data)
            with self.assertRaisesRegex(ValueError, 'rootfs version'):
                ci.verify_platform_version(path, '0.1.0-alpha.2')

    def test_release_exports_distribution_and_compatibility_downloads(self):
        version = '0.1.0-alpha.1'
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source'
            source.mkdir()
            destination = Path(directory) / 'release'
            index = {'schema': 3, 'source_revision': 'revision', 'platform_version': version, 'artifacts': {}}
            for stage in ci.STAGES:
                base = f'platform/artifacts/{version}/{stage}'
                names = ['rootfs.tar', 'manifest.json'] if stage == 'platform' else ['fixture']
                if stage == 'kernel':
                    base, names = 'kernel/artifacts/shared', ['shared.img', 'modules.tar', 'kernel.config', 'manifest.json']
                elif stage in ('diagnostic-userspace', 'compatibility-rootfs'):
                    base, names = 'compatibility-check/artifacts/' + stage, ['manifest.json']
                elif stage == 'compatibility-bundle':
                    base = 'compatibility-check/artifacts/compatibility-bundle'
                    names = ci.COMPATIBILITY_ASSETS
                files = {}
                for name in names:
                    path = source / base / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    write_release_fixture(path, version)
                    files[path.relative_to(source).as_posix()] = ci.digest(path)
                index['artifacts'][stage] = {'files': files}
            kernel = source / 'kernel/artifacts/shared'
            kernel_manifest = kernel / 'manifest.json'
            kernel_manifest.write_text(json.dumps({
                'model': 'shared', 'boot_image': 'shared.img',
                'files': {name: ci.digest(kernel / name)
                          for name in ('shared.img', 'modules.tar', 'kernel.config')},
            }))
            index['artifacts']['kernel']['files'][kernel_manifest.relative_to(source).as_posix()] = ci.digest(kernel_manifest)
            (source / 'build-index.json').write_text(json.dumps(index))
            with (patch.dict('os.environ', K2_PLATFORM_RELEASE_REQUIRED='true'),
                  patch.multiple(ci, release_version=lambda: version, git=lambda *_: 'revision'),
                  patch.object(ci, 'verify_compatibility_bundle') as verify_bundle,
                  patch.object(ci, 'archive_distribution_tools',
                               side_effect=lambda path, revision: path.write_bytes(revision.encode()))):
                ci.release_assets(source, destination)
                self.assertTrue(json.loads((destination / 'distribution-assets.json').read_text())['release_required'])
                verify_bundle.assert_called_once_with(source / 'compatibility-check/artifacts/compatibility-bundle')
                del index['artifacts']['compatibility-bundle']['files']['compatibility-check/artifacts/compatibility-bundle/kernel-test.py']
                (source / 'build-index.json').write_text(json.dumps(index))
                with self.assertRaisesRegex(ValueError, 'release files missing from the build index'):
                    ci.release_assets(source, Path(directory) / 'incomplete')
            self.assertEqual({path.name for path in destination.iterdir()},
                             {'rootfs.tar', 'kernel-test.py', 'kernel-test.zip', 'kernel-test.zip.sha256',
                              'kernel-bundle.tar', 'platform-tools.tar', 'distribution-assets.json', 'diagnostic-userspace.tar.gz'})
            record = json.loads((destination / 'distribution-assets.json').read_text())
            self.assertEqual(record['source_revision'], 'revision')
            self.assertEqual(record['files']['kernel-bundle.tar'], ci.digest(destination / 'kernel-bundle.tar'))


class ReleasedLayerReuse(unittest.TestCase):
    def write_stage(self, stage, original, released):
        import zipfile
        layers = ci.released_layers
        folder = ('kernel/artifacts/shared' if stage == 'kernel'
                  else 'compatibility-check/artifacts/' + stage)
        output = original / folder
        output.mkdir(parents=True)
        names = {'kernel': ('shared.img', 'kernel.config', 'modules.tar', 'manifest.json'),
                 'diagnostic-userspace': ('busybox', 'manifest.json'),
                 'compatibility-rootfs': ('rootfs.squashfs', 'manifest.json'),
                 'compatibility-bundle': layers.BUNDLE}[stage]
        for name in names:
            (output / name).write_text(name + '\n')
        if stage == 'compatibility-bundle':
            with zipfile.ZipFile(output / 'kernel-test.zip', 'w') as bundle:
                bundle.write(output.parent / 'compatibility-rootfs/rootfs.squashfs', 'rootfs.squashfs')
            for name in names:
                (released / name).write_bytes((output / name).read_bytes())
        if stage == 'kernel':
            with tarfile.open(released / 'kernel-bundle.tar', 'w') as archive:
                for name in names:
                    archive.add(output / name, arcname=name)
        return {'source_revision': 'original-commit', 'input_sha256': 'matching-key',
                'files': {f'{folder}/{name}': ci.digest(output / name) for name in names}}

    def test_cold_build_recovers_original_outputs_and_receipts(self):
        layers = ci.released_layers
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original, released, fresh = (root / name for name in ('original', 'release', 'fresh'))
            released.mkdir()
            records = {}
            for stage in layers.LAYERS:
                records[stage] = self.write_stage(stage, original, released)
            metadata = layers.export_layers(original, released, records)
            for stage in layers.LAYERS:
                with self.subTest(stage=stage):
                    layers.restore(fresh, stage, metadata, lambda name: released / name)
                    base, _ = layers.stage_directory(fresh, stage, records[stage]['files'])
                    self.assertEqual(ci.read_json(base / 'ci-provenance.json'), records[stage])
                    for name, expected in records[stage]['files'].items():
                        self.assertEqual(ci.digest(fresh / name), expected)

    def test_failed_verification_leaves_no_partial_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            record = {'files': {'compatibility-check/artifacts/compatibility-bundle/' + name: 'bad'
                                for name in ci.COMPATIBILITY_ASSETS}}
            asset = root / 'asset'
            asset.write_text('wrong data')
            with self.assertRaisesRegex(ValueError, 'original build receipt'):
                ci.released_layers.restore(root, 'compatibility-bundle',
                                           {'layers': {'compatibility-bundle': record}}, lambda _: asset)
            self.assertFalse((root / 'compatibility-check/artifacts/compatibility-bundle').exists())

    def test_mismatched_fingerprint_skips_payload_download(self):
        layers = ci.released_layers
        release = {'assets': [{'name': layers.METADATA}, {'name': layers.DIAGNOSTICS}], 'tag_name': 'v1.0.0'}
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', GH_TOKEN='test', GITHUB_REPOSITORY='a/b'):
            root = Path(directory)
            manifest = root / layers.METADATA
            ci.write_json(manifest, {'source_revision': 'release', 'platform_version': '1.0.0',
                                    'layers': {'kernel': {'input_sha256': 'older-inputs'}}})
            with (patch.object(layers, 'inventory', return_value=[release]),
                  patch.object(layers, 'ancestor_revision', return_value='release'),
                  patch.object(layers, 'download', return_value=manifest) as download):
                self.assertFalse(layers.recover(root, 'kernel', 'new-inputs'))
                self.assertEqual(download.call_count, 1)
