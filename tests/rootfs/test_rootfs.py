"""Exercise source extraction boundaries and the minimal-rootfs build contract."""
import importlib.util
import io
import json
import os
import subprocess
from pathlib import Path
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('rootfs_build', ROOT / 'scripts/build/build-rootfs.py')
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


class RootfsBuild(unittest.TestCase):
    def test_only_system_fingerprints_and_reinstalls_platform_service_sources(self):
        diagnostic = build.inputs('kernel-test')
        system = build.inputs('system')
        for name in build.SERVICE_SOURCES:
            self.assertNotIn(name, diagnostic)
            self.assertEqual(system[name], build.digest(ROOT / name))
        old = dict(schema=1, profile='system', source_sha256=build.SHA256, inputs=system)
        changed = dict(system, **{build.SERVICE_SOURCES[0]: 'edited-service-source'})
        self.assertTrue(build.reusable(old, dict(old, inputs=changed)))

    def test_system_hook_installs_authoritative_services_and_removes_only_known_rcs_units(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            target = base / 'target'
            for name in ('usr/lib', 'etc/k2-platform', 'etc/init.d'):
                (target / name).mkdir(parents=True, exist_ok=True)
            (target / 'etc/k2-platform/image-profile').write_text('system\n')
            for name in ('rcS', 'S50dropbear', 'S99-owner-file'):
                (target / 'etc/init.d' / name).write_text('preserved unless explicitly owned')
            host = base / 'host'
            (host / 'bin').mkdir(parents=True)
            compiler = host / 'bin/arm-linux-gcc'
            compiler.write_text('#!/bin/sh\nwhile [ "$#" -gt 1 ]; do shift; done\nprintf "synthetic compiler output" >"$1"\n')
            compiler.chmod(0o755)
            subprocess.run(['sh', str(ROOT / build.POST_BUILD), str(target)],
                           env=dict(os.environ, HOST_DIR=str(host)), check=True)
            for source, installed in (('k2-service', 'usr/sbin/k2-service'),
                                      ('ssh-prepare', 'usr/libexec/k2-platform/ssh-prepare')):
                self.assertEqual((target / installed).read_bytes(), (ROOT / 'services/platform' / source).read_bytes())
                self.assertEqual((target / installed).stat().st_mode & 0o7777, 0o755)
            self.assertFalse((target / 'etc/init.d/rcS').exists())
            self.assertFalse((target / 'etc/init.d/S50dropbear').exists())
            self.assertTrue((target / 'etc/init.d/S99-owner-file').exists())

    def test_native_hook_never_follows_linked_output_into_another_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            target = base / 'target'
            for name in ('usr/lib', 'etc/k2-platform', 'usr/libexec/k2-platform'):
                (target / name).mkdir(parents=True, exist_ok=True)
            (target / 'etc/k2-platform/image-profile').write_text('system\n')
            host = base / 'host'
            (host / 'bin').mkdir(parents=True)
            compiler = host / 'bin/arm-linux-gcc'
            compiler.write_text('#!/bin/sh\ntouch "$HOST_DIR/compiler-called"\nexit 0\n')
            compiler.chmod(0o755)
            sentinel = base / 'preserved'
            sentinel.write_bytes(b'preserved host fixture')
            helper = target / 'usr/libexec/k2-platform/state-check'
            for kind in ('symlink', 'hardlink'):
                if kind == 'symlink':
                    helper.symlink_to(sentinel)
                else:
                    os.link(sentinel, helper)
                result = subprocess.run(['sh', str(ROOT / build.POST_BUILD), str(target)],
                    env=dict(os.environ, HOST_DIR=str(host)))
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((host / 'compiler-called').exists())
                self.assertEqual(sentinel.read_bytes(), b'preserved host fixture')
                helper.unlink()

    def test_native_helper_is_recompiled_but_package_changes_cannot_reuse_the_target(self):
        old = dict(schema=1, profile='system', source_sha256=build.SHA256,
                   inputs={'rootfs/profiles/system/defconfig': 'unchanged'})
        added = dict(old, inputs=dict(old['inputs'], **{build.STATE_CHECK_SOURCE: 'native-source'}))
        self.assertTrue(build.reusable(old, added))
        changed = dict(added, inputs=dict(added['inputs'], **{build.STATE_CHECK_SOURCE: 'new-source'}))
        self.assertTrue(build.reusable(added, changed))
        self.assertFalse(build.reusable(added, old))
        changed['inputs']['rootfs/profiles/system/defconfig'] = 'changed-packages'
        self.assertFalse(build.reusable(added, changed))

    def test_source_changes_during_build_cannot_publish_a_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / 'archive'; archive.write_bytes(b'fixture')
            output = root / 'output'
            obj = output / 'build'
            (obj / 'build/busybox-1.37.0').mkdir(parents=True)
            (obj / 'build/busybox-1.37.0/.config').write_text('\n'.join(build.REQUIRED_APPLETS))
            (obj / '.config').write_text((ROOT / 'rootfs/profiles/kernel-test/defconfig').read_text())
            original = build.inputs()
            (output / '.k2-rootfs.json').write_text(json.dumps(dict(
                schema=1, profile='kernel-test', source_sha256=build.SHA256, inputs=original)))
            (output / 'artifacts').mkdir()
            manifest = output / 'artifacts/manifest.json'
            manifest.write_text('previous publication')
            changed = dict(original, **{'scripts/build/build-rootfs.py': 'changed-during-build'})
            real_digest = build.digest
            with mock.patch.object(build, 'inputs', side_effect=(original, changed)), \
                    mock.patch.object(build, 'digest', side_effect=lambda p: build.SHA256 if p == archive else real_digest(p)), \
                    mock.patch.object(build.subprocess, 'run'), \
                    mock.patch.object(build, 'check_arm'), mock.patch.object(build, 'check_export'), \
                    mock.patch.object(build, 'check_profile_export'), \
                    self.assertRaisesRegex(ValueError, 'sources changed during the build'):
                build.build(SimpleNamespace(archive=archive, output=output, downloads=root/'dl', reuse=True, jobs=2))
            self.assertFalse(manifest.exists())
            self.assertFalse((output / 'artifacts/rootfs.tar').exists())

    def test_both_profiles_resolve_distinct_overlays_and_system_tools(self):
        diagnostic = (ROOT / 'rootfs/profiles/kernel-test/defconfig').read_text()
        system = (ROOT / 'rootfs/profiles/system/defconfig').read_text()
        build.check_config(system, 'system')
        for text, profile in ((diagnostic, 'system'), (system, 'kernel-test')):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                build.check_config(text, profile)
        with self.assertRaises(ValueError):
            build.check_config(system.replace('BR2_PACKAGE_CA_CERTIFICATES=y', ''), 'system')
        with self.assertRaises(ValueError):
            build.check_config(system + '\nBR2_PACKAGE_SUDO=y\n', 'system')
        build.check_busybox_fragment((ROOT / 'rootfs/profiles/system/busybox.fragment').read_text(), 'system')
        with self.assertRaises(ValueError):
            build.check_busybox_fragment((ROOT / 'rootfs/profiles/system/busybox.fragment').read_text())

    def test_export_rejects_cross_profile_payloads_and_private_account_material(self):
        system_files = dict.fromkeys(('usr/sbin/k2-platform-init', 'usr/bin/nano', 'usr/bin/less',
            'usr/bin/zip', 'usr/bin/unzip', 'usr/bin/curl', 'usr/bin/openssl',
            'etc/ssl/certs/ca-certificates.crt', 'usr/libexec/k2-platform/state-check',
            'usr/libexec/k2-platform/ssh-prepare', 'usr/sbin/k2-service'), b'synthetic executable or certificate')
        system_files['etc/shadow'] = b'root:!:0:0:99999:7:::\nnobody:*:0:0:99999:7:::\n'
        system_files['etc/passwd'] = b'root:x:0:0:root:/root:/bin/sh\nnobody:x:65534:65534:nobody:/:/bin/false\n'
        with tempfile.TemporaryDirectory() as temporary:
            archive_path = Path(temporary) / 'rootfs.tar'
            def export(files):
                with tarfile.open(archive_path, 'w') as archive:
                    for name, data in files.items():
                        entry = tarfile.TarInfo('./' + name)
                        entry.size = len(data)
                        archive.addfile(entry, io.BytesIO(data))
            export(system_files)
            build.check_profile_export(archive_path, 'system')
            for extra in ('usr/sbin/k2-minimal-trial', 'usr/sbin/k2-slotlog',
                          'etc/private/root-password.sha512',
                          'usr/libexec/k2-platform/storage-activate',
                          'etc/init.d/S50dropbear',
                          'etc/private/ssh_host_rsa_key', 'etc/dropbear/dropbear_ed25519_host_key'):
                export(dict(system_files, **{extra: b'forbidden fixture'}))
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    build.check_profile_export(archive_path, 'system')
            export(dict(system_files, **{'etc/shadow': b'root::0:0:99999:7:::\n'}))
            with self.assertRaises(ValueError):
                build.check_profile_export(archive_path, 'system')
            export(dict(system_files, **{'etc/shadow': b'root:!:0:0:99999:7:::\nservice:$6$fixture:0:0:99999:7:::\n'}))
            with self.assertRaises(ValueError):
                build.check_profile_export(archive_path, 'system')
            export(dict(system_files, **{'etc/passwd': system_files['etc/passwd'].replace(b'/bin/false', b'/bin/sh')}))
            with self.assertRaises(ValueError):
                build.check_profile_export(archive_path, 'system')
            export({'usr/sbin/k2-minimal-init': b'fixture', 'etc/shadow': system_files['etc/shadow'],
                    'etc/passwd': system_files['etc/passwd']})
            build.check_profile_export(archive_path, 'kernel-test')
            with self.assertRaises(ValueError):
                build.check_profile_export(archive_path, 'system')

    def test_profile_inputs_exclude_other_profiles_but_keep_shared_package_hooks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ('profiles/kernel-test/defconfig', 'profiles/system/defconfig',
                         'hooks/post-build', 'configs/dropbear.localoptions.h'):
                path = root / 'rootfs' / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('synthetic input')
            with mock.patch.object(build, 'ROOT', root):
                selected = build.inputs('kernel-test')
            self.assertIn('rootfs/profiles/kernel-test/defconfig', selected)
            self.assertIn('rootfs/configs/dropbear.localoptions.h', selected)
            self.assertIn('rootfs/hooks/post-build', selected)
            self.assertNotIn('rootfs/profiles/system/defconfig', selected)
            with self.assertRaises(ValueError):
                build.inputs('../../unsafe')

    def test_profile_change_cannot_reuse_an_existing_target_tree(self):
        old = dict(schema=1, source_sha256=build.SHA256, profile='kernel-test', inputs={})
        self.assertFalse(build.reusable(old, dict(old, profile='system')))

    def test_generated_hook_bytecode_does_not_change_source_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root / 'rootfs/hooks'
            cache = folder / '__pycache__'
            cache.mkdir(parents=True)
            (folder / 'hook.py').write_text('source fixture')
            (cache / 'hook.cpython-314.pyc').write_bytes(b'generated host-specific bytecode')
            (root / 'rootfs/README.md').write_text('Developer documentation, not build input')
            with mock.patch.object(build, 'ROOT', root):
                self.assertEqual(set(build.inputs()), {'rootfs/hooks/hook.py'})

    def test_libnl_hook_removes_only_the_pinned_linker_rpath_flags(self):
        spec = importlib.util.spec_from_file_location('libnl_hook', ROOT / build.LIBNL_HOOK)
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'libtool'
            original = b'hardcode_libdir_flag_spec="\\$wl-rpath \\$wl\\$libdir"\n'
            path.write_bytes(b'preserve-this\nrunpath_var=LD_RUN_PATH\n' + original * 2)
            hook.configure(path)
            self.assertEqual(path.read_bytes(), b'preserve-this\nrunpath_var=\n' + b'hardcode_libdir_flag_spec=""\n' * 2)
            before = path.read_bytes()
            with self.assertRaisesRegex(ValueError, 'configuration changed'):
                hook.configure(path)
            self.assertEqual(path.read_bytes(), before)
            other = path.with_name('original')
            path.rename(other)
            path.symlink_to(other)
            with self.assertRaises(ValueError):
                hook.configure(path)

    def test_changed_libnl_hook_cleans_only_libnl_before_reusing_the_build(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / 'archive'; archive.write_bytes(b'fixture')
            output = root / 'output'
            (output / 'build').mkdir(parents=True)
            (output / 'build/.config').write_text((ROOT / 'rootfs/profiles/kernel-test/defconfig').read_text())
            saved = dict(schema=1, source_sha256=build.SHA256, inputs=build.inputs())
            saved['inputs'].pop(build.LIBNL_HOOK)
            (output / '.k2-rootfs.json').write_text(json.dumps(saved))
            calls = []
            def make(command, **kwargs):
                calls.append(command[-1])
                if command[-1] == 'all':
                    self.assertIn('LIBNL_POST_CONFIGURE_HOOKS+=K2_LIBNL_NO_RPATH', command)
                    raise subprocess.CalledProcessError(1, command)
            real_digest = build.digest
            with mock.patch.object(build, 'digest', side_effect=lambda p: build.SHA256 if p == archive else real_digest(p)), \
                    mock.patch.object(build.subprocess, 'run', side_effect=make), self.assertRaises(subprocess.CalledProcessError):
                build.build(SimpleNamespace(archive=archive, output=output, downloads=root/'dl', reuse=True, jobs=2))
            self.assertEqual(calls, ['defconfig', 'libnl-dirclean', 'all'])

    def test_post_build_removes_only_host_debugger_helpers(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            library = root / 'usr/lib'
            library.mkdir(parents=True)
            helper = library / 'libstdc++.so.6.0.32-gdb.py'
            helper.write_text('synthetic build-host debugger paths')
            runtime = library / 'libstdc++.so.6.0.32'
            runtime.write_bytes(b'preserved runtime fixture')
            subprocess.run(['sh', str(ROOT / build.POST_BUILD), str(root)], check=True)
            self.assertFalse(helper.exists())
            self.assertEqual(runtime.read_bytes(), b'preserved runtime fixture')
            helper.symlink_to(runtime)
            result = subprocess.run(['sh', str(ROOT / build.POST_BUILD), str(root)])
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(runtime.read_bytes(), b'preserved runtime fixture')

    def test_export_refuses_debugger_helpers_and_embedded_build_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / 'rootfs.tar'
            needle = str(ROOT).encode()
            for name, data, failure in (
                ('usr/lib/libstdc++.so.6-gdb.py', b'helper', 'debugger helper'),
                ('usr/lib/library.so', b'x' * (1024 * 1024 - 3) + needle, 'Build-host path'),
                ('etc/issue', b'K2 Unlocked minimal Linux\n', None),
            ):
                with self.subTest(name=name), tarfile.open(path, 'w') as archive:
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
                if failure:
                    with self.assertRaisesRegex(ValueError, failure):
                        build.check_export(path, (ROOT, root))
                else:
                    build.check_export(path, (ROOT, root))
            with tarfile.open(path, 'w') as archive:
                info = tarfile.TarInfo('usr/lib/unsafe-link')
                info.type = tarfile.SYMTYPE
                info.linkname = str(ROOT / 'synthetic-host-target')
                archive.addfile(info)
            with self.assertRaisesRegex(ValueError, 'metadata'):
                build.check_export(path, (ROOT, root))

    def test_reuse_allows_existing_overlay_edits_but_rejects_stale_package_layouts(self):
        old = {'schema': 1, 'source_sha256': build.SHA256,
               'inputs': {'rootfs/profiles/kernel-test/defconfig': 'profile',
                          'rootfs/profiles/kernel-test/overlay/etc/inittab': 'old-init', 'scripts/build/build-rootfs.py': 'old-wrapper'}}
        current = dict(old, inputs=dict(old['inputs'], **{'rootfs/profiles/kernel-test/overlay/etc/inittab': 'new-init',
                                                         'scripts/build/build-rootfs.py': 'new-wrapper'}))
        self.assertTrue(build.reusable(old, current))
        finalized = dict(current, inputs=dict(current['inputs'], **{build.POST_BUILD: 'cleanup'}))
        self.assertTrue(build.reusable(old, finalized))
        for changed in (dict(current['inputs'], **{'rootfs/profiles/kernel-test/defconfig': 'another-profile'}),
                        dict(current['inputs'], **{'rootfs/profiles/kernel-test/overlay/new-file': 'new'}),
                        {'rootfs/profiles/kernel-test/defconfig': 'profile'}):
            with self.subTest(inputs=changed):
                self.assertFalse(build.reusable(old, dict(current, inputs=changed)))

    def test_applet_cache_change_cleans_busybox_before_build_and_invalidates_old_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / 'archive.tar.xz'
            archive.write_bytes(b'fixture')
            output = root / 'output'
            (output / 'build').mkdir(parents=True)
            (output / 'build/.config').write_text((ROOT / 'rootfs/profiles/kernel-test/defconfig').read_text())
            saved = {'schema': 1, 'source_sha256': build.SHA256, 'inputs': build.inputs()}
            saved['inputs']['rootfs/profiles/kernel-test/busybox.fragment'] = 'previous-fragment'
            (output / '.k2-rootfs.json').write_text(json.dumps(saved))
            (output / 'artifacts').mkdir()
            manifest = output / 'artifacts/manifest.json'
            manifest.write_text('stale')
            calls = []
            def make(command, **kwargs):
                calls.append(command[-1])
                if command[-1] == 'all':
                    raise subprocess.CalledProcessError(1, ['fixture-make'])
            real_digest = build.digest
            args = SimpleNamespace(archive=archive, output=output, downloads=root / 'downloads', reuse=True, jobs=2)
            with mock.patch.object(build, 'digest', side_effect=lambda path: build.SHA256 if path == archive else real_digest(path)), \
                    mock.patch.object(build.subprocess, 'run', side_effect=make), self.assertRaises(subprocess.CalledProcessError):
                build.build(args)
            self.assertEqual(calls, ['defconfig', 'busybox-dirclean', 'all'])
            self.assertFalse(manifest.exists())

    def test_only_reviewed_busybox_applet_fragment_can_reuse_package_cache(self):
        text = (ROOT / 'rootfs/profiles/kernel-test/busybox.fragment').read_text()
        build.check_busybox_fragment(text)
        for changed in (text + 'CONFIG_TELNETD=y\n', text.replace('CONFIG_TIMEOUT=y', 'CONFIG_TIMEOUT=n')):
            with self.assertRaises(ValueError):
                build.check_busybox_fragment(changed)
        old = {'schema': 1, 'source_sha256': build.SHA256,
               'inputs': {'rootfs/profiles/kernel-test/busybox.fragment': 'old-fragment', 'rootfs/profiles/kernel-test/defconfig': 'same'}}
        new = dict(old, inputs=dict(old['inputs'], **{'rootfs/profiles/kernel-test/busybox.fragment': 'new-fragment'}))
        self.assertTrue(build.reusable(old, new))
        new['inputs']['rootfs/profiles/kernel-test/defconfig'] = 'changed'
        self.assertFalse(build.reusable(old, new))

    def test_resolved_configuration_artifact_removes_build_host_paths(self):
        raw = 'BR2_DEFCONFIG="' + str(ROOT / 'rootfs/profiles/kernel-test/defconfig') + '"\n'
        portable = build.portable_config(raw)
        self.assertNotIn(str(ROOT), portable)
        self.assertIn('${PLATFORM_ROOT}/rootfs/profiles/kernel-test/defconfig', portable)
        with self.assertRaises(ValueError):
            build.portable_config('BR2_DEFCONFIG="/home/<UNEXPECTED_HOST>/config"\n')

    def test_bad_archive_is_refused_before_creating_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            archive = root / 'source.tar.xz'
            archive.write_bytes(b'not the pinned source')
            output = root / 'output'
            with self.assertRaises(ValueError):
                build.build(SimpleNamespace(archive=archive, output=output, reuse=False))
            self.assertFalse(output.exists())

    def test_profile_rejects_login_console_bootloader_and_missing_wireless_database(self):
        profile = (ROOT / 'rootfs/profiles/kernel-test/defconfig').read_text()
        build.check_config(profile)
        for option in ('BR2_TARGET_ENABLE_ROOT_LOGIN', 'BR2_TARGET_GENERIC_GETTY', 'BR2_TARGET_UBOOT'):
            with self.subTest(option=option), self.assertRaises(ValueError):
                build.check_config(profile + '\n' + option + '=y\n')
        with self.assertRaises(ValueError):
            build.check_config(profile.replace('BR2_PACKAGE_WIRELESS_REGDB=y', ''))

    def test_target_skeleton_link_cannot_redirect_an_extracted_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            outside = root / 'outside'
            outside.mkdir()
            sentinel = outside / 'sentinel'
            sentinel.write_text('unchanged')
            destination = root / 'source'
            destination.mkdir()
            archive = io.BytesIO()
            prefix = 'buildroot-' + build.VERSION
            with tarfile.open(fileobj=archive, mode='w') as writer:
                entry = tarfile.TarInfo(prefix + '/skeleton/link')
                entry.type = tarfile.SYMTYPE
                entry.linkname = str(outside)
                writer.addfile(entry)
                entry = tarfile.TarInfo(prefix + '/skeleton/link/sentinel')
                entry.size = 7
                writer.addfile(entry, io.BytesIO(b'changed'))
            archive.seek(0)
            with tarfile.open(fileobj=archive) as reader:
                with self.assertRaises(tarfile.OutsideDestinationError):
                    reader.extractall(destination, filter=build.source_filter)
            self.assertEqual(sentinel.read_text(), 'unchanged')

    def test_unexpected_top_level_source_is_rejected(self):
        entry = tarfile.TarInfo('another-source/file')
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(ValueError):
            build.source_filter(entry, folder)


if __name__ == '__main__':
    unittest.main()
