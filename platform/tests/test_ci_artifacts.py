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

from tests.git_fixture import isolated_git_environment

SCRIPT = Path(__file__).resolve().parents[2] / 'platform/build/build-artifacts.py'
SPEC = importlib.util.spec_from_file_location('platform_ci', SCRIPT)
ci = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ci)


def setUpModule():
    # Test fingerprints and manifests must not depend on repository variables.
    versions = patch.dict('os.environ', K2_KERNEL_VERSION='1.0.0', K2_COMPATIBILITY_VERSION='1.0.0')
    versions.start()
    unittest.addModuleCleanup(versions.stop)


class CandidateReuse(unittest.TestCase):
    @isolated_git_environment()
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

    @isolated_git_environment()
    def test_splash_changes_invalidate_only_the_platform_layer(self):
        names = ('platform/rootfs/profiles/system/openrc/k2-early-splash',
                 'platform/rootfs/profiles/system/openrc/k2-early-splash-handoff',
                 'platform/rootfs/profiles/system/assets/boot-splash.gif')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in names:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'initial splash input')
            subprocess.run(['git', 'init', '-q', str(root)], check=True, capture_output=True)
            subprocess.run(['git', '-C', str(root), 'add', '.'], check=True, capture_output=True)
            with (patch.object(ci, 'ROOT', root),
                  patch.object(ci, 'parent_inputs', return_value={}),
                  patch.object(ci, 'host_identity', return_value={'distribution': 'test'}),
                  patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='1.0.0')):
                stages = ('kernel', 'alpine', 'linux-base', 'platform')
                before = {stage: ci.fingerprint(stage) for stage in stages}
                for name in names:
                    with self.subTest(source=name):
                        path = root / name
                        path.write_bytes(b'updated splash input')
                        after = {stage: ci.fingerprint(stage) for stage in stages}
                        self.assertNotEqual(before['platform'], after['platform'])
                        unaffected = ('kernel', 'alpine', 'linux-base')
                        self.assertEqual({stage: before[stage] for stage in unaffected},
                                         {stage: after[stage] for stage in unaffected})
                        path.write_bytes(b'initial splash input')

    @isolated_git_environment()
    def test_runtime_policy_change_invalidates_only_runtime_layer_fingerprints(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy = root / 'platform/build/support/runtime_contents.py'
            policy.parent.mkdir(parents=True)
            policy.write_text('# initial policy\n')
            subprocess.run(['git', 'init', '-q', str(root)], check=True, capture_output=True)
            subprocess.run(['git', '-C', str(root), 'add', str(policy.relative_to(root))],
                           check=True, capture_output=True)
            with (patch.object(ci, 'ROOT', root),
                  patch.object(ci, 'parent_inputs', return_value={}),
                  patch.object(ci, 'host_identity', return_value={'distribution': 'test'}),
                  patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='1.0.0')):
                stages = ('kernel', 'alpine', 'linux-base', 'platform')
                before = {stage: ci.fingerprint(stage) for stage in stages}
                policy.write_text('# updated policy\n')
                after = {stage: ci.fingerprint(stage) for stage in stages}
            for stage in ('alpine', 'linux-base', 'platform'):
                self.assertNotEqual(before[stage], after[stage], stage)
            self.assertEqual(before['kernel'], after['kernel'])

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


class ParallelLayers(unittest.TestCase):
    def test_round_trip_preserves_verified_receipts_and_file_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = root / 'inputs'
            with (patch.object(ci, 'ROOT', root),
                  patch.object(ci, 'location', side_effect=lambda stage: root / 'outputs' / stage),
                  patch.object(ci, 'outputs', side_effect=lambda stage: [ci.location(stage) / 'payload']),
                  patch.object(ci, 'fingerprint', side_effect=lambda stage: stage)):
                for group, stages in ci.PARALLEL_LAYERS.items():
                    for stage in stages:
                        payload, = ci.outputs(stage)
                        payload.parent.mkdir(parents=True)
                        payload.write_text(stage)
                        payload.chmod(0o755)
                        ci.write_json(ci.receipt(stage), {'input_sha256': stage, 'files': {
                            payload.relative_to(root).as_posix(): ci.digest(payload),
                        }})
                    ci.archive_layers(inputs / f'platform-layer-inputs-{group}/layers.tar', stages)
                    for stage in stages:
                        payload, = ci.outputs(stage)
                        payload.unlink()
                        ci.receipt(stage).unlink()
                ci.restore_layers(inputs)
                payload, = ci.outputs('diagnostic-userspace')
                self.assertEqual(payload.stat().st_mode & 0o777, 0o755)
                payload.write_text('changed payload')
                with self.assertRaisesRegex(ValueError, 'provenance verification'):
                    ci.verify_layer('diagnostic-userspace')


class StageFingerprints(unittest.TestCase):
    def test_release_version_override_only_changes_final_rootfs_key(self):
        with patch.multiple(ci, git=lambda *_: '', host_identity=lambda: {}, parent_inputs=lambda _: {}):
            with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='2.0.0-beta.1'):
                keys = {stage: ci.fingerprint(stage) for stage in ('kernel', *ci.PROFILES)}
                self.assertEqual(ci.artifact_root().name, '2.0.0-beta.1')
            with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='2.0.0'):
                for stage in ('kernel', 'alpine', 'linux-base'):
                    self.assertEqual(keys[stage], ci.fingerprint(stage))
                self.assertNotEqual(keys['platform'], ci.fingerprint('platform'))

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

    @isolated_git_environment()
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

    @isolated_git_environment()
    def test_registry_only_update_reuses_exact_compatibility_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            launcher = root / 'compatibility-check/installer/install.py'
            launcher.parent.mkdir(parents=True)
            registry = launcher.with_name('confirmed-hardware.json')
            launcher.write_text('launcher')
            registry.write_text('registry')
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            subprocess.run(['git', '-C', str(root), 'add', '.'], check=True)
            with patch.multiple(ci, ROOT=root, read_json=lambda _: {'files': {}}):
                original = ci.fingerprint('compatibility-bundle')
                registry.write_text('more physical evidence')
                self.assertEqual(ci.fingerprint('compatibility-bundle'), original)
                launcher.write_text('changed launcher code')
                self.assertNotEqual(ci.fingerprint('compatibility-bundle'), original)

    def test_parent_output_change_invalidates_child(self):
        with (patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='1.0.0'),
              patch.multiple(ci, git=lambda *_: '', host_identity=lambda: {'distribution': 'test'})):
            with patch.object(ci, 'parent_inputs', return_value={'rootfs': 'first'}):
                first = ci.fingerprint('linux-base')
            with patch.object(ci, 'parent_inputs', return_value={'rootfs': 'second'}):
                self.assertNotEqual(first, ci.fingerprint('linux-base'))


class ExtendedVerification(unittest.TestCase):
    def test_compatibility_bundle_uses_reusable_fingerprint_identity(self):
        key = 'a' * 64
        with (patch.object(ci, 'fingerprint', return_value=key),
              patch.object(ci, 'kernel_directory', return_value=Path('kernel')),
              patch.object(ci.subprocess, 'run') as run):
            ci.build_compatibility('compatibility-bundle')
        command = run.call_args.args[0]
        self.assertEqual(command[command.index('--release') + 1], 'compat-' + key)

    def test_forced_layer_skips_every_restore_step(self):
        action = ci.ROOT / '.github/actions/platform-layer/action.yml'
        steps = action.read_text().split('    - name: ')[1:]
        restore_steps = [step for step in steps if step.startswith(
            ('Restore exact layer', 'Fetch earlier verified outputs', 'Recover matching released layer'))]
        self.assertEqual(len(restore_steps), 3)
        for step in restore_steps:
            self.assertIn("if: env.K2_FORCE_REBUILD != 'true' && inputs.layer != env.K2_FORCE_STAGE", step)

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


class BaseArchiveReuse(unittest.TestCase):
    def produce(self, stage):
        folder = ci.location(stage)
        folder.mkdir(parents=True)
        archive = folder / 'rootfs.tar'
        version = ci.release_version()
        data = f'ID=alpine\nLAYER={stage}\n'
        if stage == 'platform':
            data += f'K2_PLATFORM_VERSION="{version}"\n'
        write_rootfs_fixture(archive, data.encode())
        manifest = {'schema': 1, 'profile': ci.PROFILES[stage], 'platform_version': version,
                    'artifacts': {'rootfs.tar': {'bytes': archive.stat().st_size, 'sha256': ci.digest(archive)}},
                    'contains_credentials': False, 'contains_printer_identity': False}
        parents = ci.PARENTS.get(stage, ())
        if parents:
            manifest['parent_rootfs_sha256'] = ci.digest(ci.location(parents[0]) / 'rootfs.tar')
        ci.write_json(folder / 'manifest.json', manifest)

    def environment(self, root):
        return patch.multiple(ci, ROOT=root, WORK=root / 'work', CANDIDATE=root / 'candidate',
                              git=lambda *args: 'verified-source' if args[0] == 'rev-parse' else '',
                              artifact_root=lambda: root / 'platform/artifacts' / ci.release_version())

    def prepare_version(self, version):
        with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION=version):
            for stage in ci.PROFILES:
                ci.ensure(stage)
            ci.verify_platform_version(ci.location('platform') / 'rootfs.tar', version)

    def test_beta_to_stable_builds_only_the_versioned_final_platform(self):
        with tempfile.TemporaryDirectory() as directory, self.environment(Path(directory)):
            with patch.object(ci, 'build', side_effect=self.produce) as build:
                self.prepare_version('1.2.3-beta.1')
                self.prepare_version('1.2.3')
                self.assertEqual([call.args[0] for call in build.call_args_list],
                                 ['alpine', 'linux-base', 'platform', 'platform'])
            artifacts = Path(directory) / 'platform/artifacts'
            for stage in ('alpine', 'linux-base'):
                before, after = (artifacts / version / stage for version in ('1.2.3-beta.1', '1.2.3'))
                self.assertEqual(ci.digest(before / 'rootfs.tar'), ci.digest(after / 'rootfs.tar'))
                self.assertTrue((before / 'rootfs.tar').samefile(after / 'rootfs.tar'))
                self.assertEqual(ci.read_json(after / 'manifest.json')['platform_version'], '1.2.3')
                proof = ci.read_json(after / 'ci-provenance.json')
                self.assertEqual(proof['source_revision'], 'verified-source')
                self.assertEqual(proof['built_for_version'], '1.2.3-beta.1')

    def test_workflow_candidate_reuses_previous_version_and_rejects_changed_bytes(self):
        with tempfile.TemporaryDirectory() as directory, self.environment(Path(directory)):
            with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='1.2.3-alpha.1'):
                with patch.object(ci, 'build', side_effect=self.produce):
                    ci.ensure('alpine')
                record = ci.read_json(ci.receipt('alpine'))
                for name in record['files']:
                    target = ci.CANDIDATE / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes((ci.ROOT / name).read_bytes())
                ci.write_json(ci.CANDIDATE / 'build-index.json',
                              {'platform_version': '1.2.3-alpha.1', 'artifacts': {'alpine': record}})
            with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='1.2.3-beta.1'):
                self.assertTrue(ci.reuse_candidate('alpine', ci.fingerprint('alpine')))
                self.assertEqual(ci.read_json(ci.receipt('alpine'))['source_revision'], 'verified-source')
            with patch.dict('os.environ', K2_PLATFORM_RELEASE_VERSION='1.2.3-beta.2'):
                archive, = ci.CANDIDATE.rglob('rootfs.tar')
                archive.write_bytes(b'damaged')
                with self.assertRaisesRegex(ValueError, 'verified'):
                    ci.reuse_candidate('alpine', ci.fingerprint('alpine'))
                self.assertFalse(ci.location('alpine').exists())

    def test_versioned_local_archive_is_ineligible(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'rootfs.tar'
            write_rootfs_fixture(archive, b'ID=alpine\nK2_PLATFORM_VERSION="1.2.3"\n')
            with self.assertRaisesRegex(ValueError, 'version stamp'):
                ci.base_archives.check_unversioned(archive, {})
            with self.assertRaisesRegex(ValueError, 'Explicitly versioned'):
                ci.base_archives.check_unversioned(archive, {'build_mode': 'release'})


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
            self.assert_release_manifest(destination)


    def assert_release_manifest(self, destination):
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
