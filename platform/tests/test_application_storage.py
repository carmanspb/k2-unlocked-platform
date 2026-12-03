"""Exercise shared application storage on temporary directories."""
import os
from pathlib import Path
import runpy
import stat
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
storage = runpy.run_path(
    str(ROOT / 'platform/services/platform/prepare-application-storage'))


class ApplicationStorage(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.gcodes = self.root / 'printer_data/gcodes'

    def prepare(self):
        with storage['directory'](self.root) as udisk:
            storage['prepare_uploads'](udisk, os.getgid(), os.getuid())

    def test_shared_directory_permissions_leave_existing_files_intact(self):
        self.gcodes.mkdir(parents=True)
        old = self.gcodes / 'existing.gcode'
        old.write_text('G90\n')
        old.chmod(0o600)
        before = old.stat()
        self.prepare()
        self.prepare()
        info = self.gcodes.stat()
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o2775)
        self.assertEqual(info.st_gid, os.getgid())
        after = old.stat()
        self.assertEqual((after.st_uid, after.st_gid, after.st_mode),
                         (before.st_uid, before.st_gid, before.st_mode))
        self.assertEqual(old.read_text(), 'G90\n')

    def test_creates_missing_gcode_destination(self):
        self.prepare()
        self.assertTrue(self.gcodes.is_dir())
        self.assertEqual(stat.S_IMODE(self.gcodes.stat().st_mode), 0o2775)

    def test_refuses_symlinks_at_each_shared_path(self):
        elsewhere = self.root / 'elsewhere'
        elsewhere.mkdir(mode=0o700)
        self.gcodes.parent.symlink_to(elsewhere)
        with self.assertRaises(OSError):
            self.prepare()
        self.gcodes.parent.unlink()
        self.gcodes.parent.mkdir()
        self.gcodes.symlink_to(elsewhere)
        with self.assertRaises(OSError):
            self.prepare()
        self.assertEqual(stat.S_IMODE(elsewhere.stat().st_mode), 0o700)

    def prepare_scratch(self):
        account = (os.getuid(), os.getgid())
        with storage['directory'](self.root) as udisk:
            storage['prepare_scratch'](udisk, account, account, *account)

    def test_scratch_modes_and_existing_frames(self):
        base = self.root / '.k2-unlocked'
        base.mkdir()
        self.prepare_scratch()
        scratch = base / 'scratch'
        frame = scratch / 'timelapse/frame.jpg'
        frame.write_bytes(b'frame')
        self.prepare_scratch()
        self.assertEqual(frame.read_bytes(), b'frame')
        self.assertEqual(stat.S_IMODE(scratch.stat().st_mode), 0o755)
        for name in ('nginx', 'nginx/client_body', 'nginx/fastcgi', 'nginx/proxy',
                     'nginx/scgi', 'nginx/uwsgi', 'timelapse'):
            self.assertEqual(stat.S_IMODE((scratch / name).stat().st_mode), 0o700)

    def test_scratch_rejects_linked_service_directory(self):
        scratch = self.root / '.k2-unlocked/scratch'
        scratch.mkdir(parents=True)
        (scratch / 'nginx').symlink_to(self.root)
        with self.assertRaises(OSError):
            self.prepare_scratch()
