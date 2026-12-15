"""Check selected media-runtime extraction without installing APKs."""
import io
from pathlib import Path
import runpy
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'shared'))
MEDIA = runpy.run_path(str(ROOT / 'platform/build/support/media_runtime.py'))


class MediaRuntime(unittest.TestCase):
    def fixture(self, root, members):
        archive = root / 'fixture.apk'
        with tarfile.open(archive, 'w') as stream:
            for name, kind, data in members:
                member = tarfile.TarInfo(name)
                member.mode = 0o755
                if kind == 'file':
                    member.size = len(data)
                    stream.addfile(member, io.BytesIO(data))
                else:
                    member.type = tarfile.SYMTYPE
                    member.linkname = data
                    stream.addfile(member)
        return archive

    def test_selected_files_and_relative_library_links(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = self.fixture(root, [('usr/lib/test.so.1', 'file', b'ELF'),
                                          ('usr/lib/test.so', 'link', 'test.so.1'),
                                          ('usr/lib/unselected.so', 'file', b'omit')])
            target = root / 'target'
            MEDIA['install_package'](archive, {'files': ['usr/lib/test.so.1', 'usr/lib/test.so']}, target)
            self.assertEqual((target / 'usr/lib/test.so').read_bytes(), b'ELF')
            self.assertFalse((target / 'usr/lib/unselected.so').exists())
            with self.assertRaisesRegex(ValueError, 'overwrite'):
                MEDIA['install_package'](archive, {'files': ['usr/lib/test.so.1']}, target)

    def test_missing_duplicate_and_escaping_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = self.fixture(root, [('usr/lib/test.so', 'link', '../../etc/shadow')])
            for paths in (['usr/lib/missing'], ['usr/lib/test.so'] * 2,
                          ['usr/lib/../../etc/shadow'], ['usr/lib/test.so']):
                with self.subTest(paths=paths), self.assertRaises(ValueError):
                    MEDIA['install_package'](archive, {'files': paths}, root / 'target')

    def test_archive_cannot_write_through_parent_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = self.fixture(root, [('usr/lib/test.so', 'file', b'ELF')])
            target = root / 'target'
            target.mkdir()
            (target / 'usr').symlink_to(root, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, 'parent is a symlink'):
                MEDIA['install_package'](archive, {'files': ['usr/lib/test.so']}, target)
            self.assertFalse((root / 'lib/test.so').exists())
