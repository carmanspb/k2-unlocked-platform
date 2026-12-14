"""Check exported contents and reject regressions in actual runtime archives."""
import io
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'platform/build/support'))
from rootfs_tree import export_tar
from runtime_contents import unwanted_runtime_files, validate_runtime_archive

PYTHON = 'usr/lib/python3.14'
NUMPY = PYTHON + '/site-packages/numpy'
CHECKER = ROOT / 'platform/validate/runtime-archive.py'


class RuntimeContents(unittest.TestCase):
    def test_export_keeps_runtime_apis_bytecode_and_notices_but_not_tests(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'target'
            kept = ['lib/apk/db/installed', NUMPY + '/testing/__init__.py',
                    NUMPY + '/__pycache__/__init__.cpython-314.pyc',
                    PYTHON + '/unittest/__init__.py', 'usr/lib/libmath.so',
                    'usr/share/licenses/package/LICENSE', 'usr/share/data/tests/example']
            removed = [NUMPY + '/_core/tests/data/input.npy',
                       NUMPY + '/_core/tests/__pycache__/test_one.pyc',
                       PYTHON + '/site-packages/scipy/benchmarks/time_fit.py',
                       PYTHON + '/test/test_math.py', NUMPY + '/_core/_multiarray_umath.pyi',
                       'usr/include/library.h',
                       'usr/lib/libmath.a', 'usr/lib/debug/library.debug',
                       'usr/lib/k2-unlocked/venvs/app/compile.c']
            for name in kept + removed:
                path = target / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'' if name == 'lib/apk/db/installed' else b'fixture')
            self.assertTrue(set(removed) <= set(unwanted_runtime_files(target)))
            archive = root / 'rootfs.tar'
            export_tar(target, archive)
            validate_runtime_archive(archive)
            with tarfile.open(archive) as output:
                names = set(output.getnames())
                self.assertTrue(set(kept) <= names)
                self.assertFalse(set(removed) & names)
            self.assertTrue(all((target / name).exists() for name in removed))

    def test_filtered_hardlink_does_not_break_a_kept_runtime_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'target'
            database = target / 'lib/apk/db/installed'
            database.parent.mkdir(parents=True)
            database.touch()
            test_data = target / NUMPY / 'tests/data.bin'
            test_data.parent.mkdir(parents=True)
            test_data.write_bytes(b'needed runtime data')
            runtime_data = target / NUMPY / 'zz_runtime.bin'
            os.link(test_data, runtime_data)
            archive = root / 'rootfs.tar'
            export_tar(target, archive)
            with tarfile.open(archive) as output:
                self.assertEqual(output.extractfile(runtime_data.relative_to(target).as_posix()).read(),
                                 b'needed runtime data')

    def test_ci_checker_rejects_development_content_and_accepts_runtime(self):
        for name, allowed in [(NUMPY + '/tests/test_fit.py', False),
                              ('usr/include/math.h', False), ('usr/lib/libmath.a', False),
                              (NUMPY + '/testing/__init__.py', True),
                              ('usr/share/licenses/package/LICENSE', True),
                              ('../../escape', False)]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                archive = Path(directory) / 'rootfs.tar'
                with tarfile.open(archive, 'w') as output:
                    member = tarfile.TarInfo(name)
                    member.size = 7
                    output.addfile(member, io.BytesIO(b'fixture'))
                result = subprocess.run([sys.executable, str(CHECKER), str(archive)], capture_output=True)
                self.assertEqual(result.returncode == 0, allowed, result.stderr.decode())

    def test_checker_rejects_a_link_to_excluded_content(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / 'rootfs.tar'
            with tarfile.open(archive, 'w') as output:
                member = tarfile.TarInfo(NUMPY + '/runtime.dat')
                member.type = tarfile.LNKTYPE
                member.linkname = NUMPY + '/tests/data.dat'
                output.addfile(member)
            with self.assertRaisesRegex(ValueError, 'Non-runtime content'):
                validate_runtime_archive(archive)
