# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Module archive selection, path safety and reproducible target metadata."""
import hashlib
import importlib.util
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('kernel_modules', ROOT / 'kernel/build/kernel-modules.py')
modules = importlib.util.module_from_spec(spec)
spec.loader.exec_module(modules)


class ModuleArtifacts(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.obj = self.base / 'objects'
        (self.obj / 'include/config').mkdir(parents=True)
        (self.obj / 'include/config/kernel.release').write_text('6.18.66-fixture\n')
        (self.obj / 'net/wireless').mkdir(parents=True)
        (self.obj / 'net/wireless/cfg80211.ko').write_bytes(b'fixture-module')
        (self.obj / 'stale-controller.ko').write_bytes(b'not-in-this-build')
        (self.obj / 'modules.order').write_text('net/wireless/cfg80211.o\n')
        for name in ('modules.builtin', 'modules.builtin.modinfo'):
            (self.obj / name).write_bytes(b'')

    def depmod(self, command, **kwargs):
        root = Path(command[2]) / 'lib/modules' / command[-1]
        (root / 'modules.dep').write_text('kernel/net/wireless/cfg80211.ko:\n')

    def test_normal_archive_uses_only_current_build_order_and_has_portable_metadata(self):
        hashes = []
        for name in ('first', 'second'):
            output = self.base / name
            output.mkdir()
            with mock.patch.object(modules.shutil, 'which', return_value='/usr/sbin/depmod'), \
                    mock.patch.object(modules.subprocess, 'run', side_effect=self.depmod):
                modules.package_modules(self.obj, output)
            archive = output / 'modules.tar'
            hashes.append(hashlib.sha256(archive.read_bytes()).hexdigest())
            with tarfile.open(archive) as source:
                names = source.getnames()
                self.assertIn('lib/modules/6.18.66-fixture/kernel/net/wireless/cfg80211.ko', names)
                self.assertFalse(any('stale-controller' in path for path in names))
                self.assertEqual(source.extractfile('lib/modules/6.18.66-fixture/modules.order').read(),
                                 b'kernel/net/wireless/cfg80211.ko\n')
                for member in source:
                    self.assertEqual((member.uid, member.gid, member.mtime, member.mode), (0, 0, 0, 0o644))
        self.assertEqual(hashes[0], hashes[1])

    def test_previous_kernel_module_release_is_rejected(self):
        (self.obj / 'include/config/kernel.release').write_text('6.18.37-fixture\n')
        (self.obj / 'modules.order').write_text('net/wireless/cfg80211.o\n')
        with self.assertRaisesRegex(ValueError, 'Invalid module release'):
            modules.package_modules(self.obj, self.base / 'artifacts')

    def test_restricted_inventory_still_rejects_extra_modules(self):
        output = self.base / 'output'
        output.mkdir()
        with self.assertRaisesRegex(ValueError, 'Unexpected module inventory'):
            modules.package_modules(self.obj, output, expected_names={'cfg80211.ko'})
        self.assertEqual(list(output.iterdir()), [])

    def test_order_cannot_read_outside_build_tree_or_repeat_entries(self):
        output = self.base / 'output'
        output.mkdir()
        outside = self.base / 'private.ko'
        outside.write_bytes(b'private-sentinel')
        linked = self.obj / 'linked.ko'
        linked.symlink_to(outside)
        for order in ('../private.ko\n', 'linked.ko\n',
                      'net/wireless/cfg80211.o\nnet/wireless/cfg80211.o\n',
                      'net/wireless/cfg80211.o\nnet/wireless/cfg80211.ko\n'):
            (self.obj / 'modules.order').write_text(order)
            with self.subTest(order=order), self.assertRaises(ValueError):
                modules.package_modules(self.obj, output)
            self.assertEqual(list(output.iterdir()), [])
        self.assertEqual(outside.read_bytes(), b'private-sentinel')


if __name__ == '__main__':
    unittest.main()
