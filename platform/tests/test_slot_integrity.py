"""Exercise read-only slot inspection using disposable ext4 images."""
import hashlib
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'platform/slot-trial'))
import slot_integrity as integrity

SPEC = importlib.util.spec_from_file_location('slot_rootfs', ROOT / 'platform/build/support/slot_rootfs.py')
packer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(packer)


@unittest.skipUnless(all(shutil.which(name) for name in ('debugfs', 'mke2fs', 'e2fsck', 'mksquashfs')),
                     'e2fsprogs and squashfs-tools required')
class SlotIntegrity(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        tree = self.root / 'slot'
        for name in integrity.DIRECTORIES:
            (tree / name).mkdir(parents=True, exist_ok=True)
        base = self.root / 'base'
        base.mkdir()
        (base / 'README').write_text('immutable fixture')
        subprocess.run(['mksquashfs', base, tree / 'base.squashfs', '-noappend',
                        '-processors', '1', '-no-progress'], check=True, capture_output=True)
        (tree / 'sbin/init').write_bytes(b'fixture init')
        (tree / 'sbin/init').chmod(0o755)
        upper = self.root / 'overlay'
        (upper / 'upper').mkdir(parents=True)
        (upper / 'work').mkdir()
        self.writable = tree / 'writable.ext4'
        packer.make_ext4(upper, self.writable, 128 * integrity.MIB)
        self.original = self.root / 'reviewed.ext4'
        self.size = 300 * integrity.MIB
        packer.make_ext4(tree, self.original, self.size, ('-N', '128', '-J', 'size=4'))
        self.manifest = {'layout': 'squashfs-overlay', 'compressed_bytes': (tree / 'base.squashfs').stat().st_size,
                         'writable_image_bytes': self.writable.stat().st_size,
                         'immutable_sha256': {name: hashlib.sha256((tree / name).read_bytes()).hexdigest()
                                              for name in integrity.IMMUTABLE}}
        self.tree = tree
        self.staged = self.root / 'staged.ext4'

    def repack(self):
        packer.make_ext4(self.tree, self.staged, self.size, ('-N', '128', '-J', 'size=4'))

    def debugfs(self, image, command):
        subprocess.run(['debugfs', '-w', '-R', command, image], check=True, capture_output=True)

    def verify(self, manifest=None):
        with self.staged.open('rb') as staged, self.original.open('rb') as original:
            integrity.verify(staged.fileno(), original.fileno(), self.size,
                             self.manifest if manifest is None else manifest, self.root)

    @unittest.skipUnless(shutil.which('sqfstar'), 'sqfstar required')
    def test_packer_records_the_immutable_files_in_the_actual_container(self):
        rootfs = self.root / 'rootfs.tar'
        with tarfile.open(rootfs, 'w') as archive:
            archive.add(self.root / 'base/README', arcname='README')
        # Exercise real SquashFS/ext4 packing while substituting a fixture
        # executable for the ARM compiler output (no target toolchain needed).
        compiler = self.root / 'fixture-compiler'
        compiler.write_text('#!/bin/sh\nif [ "$1" = -dumpmachine ]; then echo arm-linux-musleabihf; exit; fi\n'
                            'while [ "$1" != -o ]; do shift; done\nprintf init > "$2"\nchmod 755 "$2"\n')
        compiler.chmod(0o700)
        manifest = packer.build_slot_rootfs(rootfs, self.staged, compiler)
        self.assertEqual(manifest['immutable_sha256']['sbin/init'], hashlib.sha256(b'init').hexdigest())
        self.verify(manifest)

    def test_accepts_changed_overlay_without_changing_staged_bytes(self):
        new = self.root / 'runtime.txt'
        new.write_text('legitimate overlay change')
        self.debugfs(self.writable, f'write {new} /upper/runtime.txt')
        self.repack()
        with self.staged.open('rb') as stream:
            before = hashlib.file_digest(stream, 'sha256').hexdigest()
        self.verify()
        # Older packages without component metadata use the reviewed original.
        legacy = {key: value for key, value in self.manifest.items() if key != 'immutable_sha256'}
        self.verify(legacy)
        with self.staged.open('rb') as stream:
            self.assertEqual(before, hashlib.file_digest(stream, 'sha256').hexdigest())
        self.assertEqual(list(self.root.glob('.k2-slot-check-*')), [])

    def test_rejects_corrupted_immutable_components(self):
        path = self.tree / 'sbin/init'
        path.write_bytes(b'corrupt init')
        self.repack()
        with self.assertRaisesRegex(ValueError, 'immutable SquashFS or slot init checksum'):
            self.verify()

    def test_rejects_changed_squashfs_even_when_geometry_is_preserved(self):
        with (self.tree / 'base.squashfs').open('r+b') as stream:
            stream.seek(128)
            value = stream.read(1)
            stream.seek(128)
            stream.write(bytes([value[0] ^ 1]))
        self.repack()
        with self.assertRaisesRegex(ValueError, 'immutable SquashFS or slot init checksum'):
            self.verify()

    def test_rejects_dirty_overlay_journal(self):
        self.debugfs(self.writable, 'set_super_value state 0')
        self.repack()
        with self.assertRaisesRegex(ValueError, 'not clean'):
            self.verify()

    def test_rejects_invalid_writable_layout(self):
        self.debugfs(self.writable, 'rmdir /work')
        self.repack()
        with self.assertRaisesRegex(ValueError, 'writable overlay layout'):
            self.verify()

    def test_rejects_corrupted_overlay_filesystem(self):
        with self.writable.open('r+b') as stream:
            stream.seek(1024 + 56)
            stream.write(b'\0\0')
        self.repack()
        with self.assertRaisesRegex(ValueError, 'ext4 filesystem geometry'):
            self.verify()
