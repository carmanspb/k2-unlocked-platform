# SPDX-License-Identifier: GPL-3.0-only
"""Host-only lifecycle tests; no printer, boot environment or network access."""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

SOURCE = Path(__file__).resolve().parents[1] / 'installer/install.py'
spec = importlib.util.spec_from_file_location('compatibility_setup_cleanup', SOURCE)
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)
KERNEL = '6.18.66-k2unlocked-1.0.1'


class CompatibilityCleanup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.owner = Path(self.temp.name)
        self.package = self.owner / 'bundle'
        self.package.mkdir(mode=0o700)
        (self.package / 'images').mkdir(mode=0o700)
        (self.package / 'images/boot.img').write_bytes(b'fixture kernel')
        (self.package / 'release.json').write_text('{}')
        (self.package / 'kernel-test.lock').touch(mode=0o600)
        self.manifest = {'files': {'images/boot.img': hashlib.sha256(b'fixture kernel').hexdigest()}}
        self.reports = self.owner / 'results'
        self.reports.mkdir(mode=0o700)
        self.archive = self.reports / ('compatibility-check-' + KERNEL + '.zip')
        self.write_report()
        for path in self.package.rglob('*'):
            if path.is_file():
                path.chmod(0o600)

    def write_report(self, restored=True, kept=False):
        with zipfile.ZipFile(self.archive, 'w') as report:
            report.writestr('result.json', json.dumps(dict(stock_restored=restored, test_slot_kept=kept,
                                                         status='passed', kernel=KERNEL)))
            report.writestr('summary.txt', 'Kernel compatibility result: PASSED\nTested kernel: ' + KERNEL + '\n')
        self.archive.chmod(0o600)

    def test_finished_check_removes_only_bundle_and_keeps_reusable_report(self):
        setup.schedule_cleanup(self.package, self.manifest, self.archive)
        setup.finish_cleanup(self.owner)
        self.assertEqual(list(self.owner.iterdir()), [self.reports])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(setup.show_saved_report(self.owner), 0)
        self.assertIn('Tested kernel: ' + KERNEL, output.getvalue())
        setup.finish_cleanup(self.owner)

    def test_interrupted_deletion_resumes_without_bundle_runtime(self):
        setup.schedule_cleanup(self.package, self.manifest, self.archive)
        original = Path.unlink
        def interrupt(path, *args, **kwargs):
            if path.name == 'kernel-test.lock':
                raise OSError('simulated power loss')
            return original(path, *args, **kwargs)
        with mock.patch.object(Path, 'unlink', interrupt), self.assertRaises(OSError):
            setup.finish_cleanup(self.owner)
        self.assertTrue((self.owner / '.cleanup.json').is_file())
        setup.finish_cleanup(self.owner)
        self.assertFalse(self.package.exists())
        self.assertTrue(self.archive.is_file())

    def test_unfinished_recovery_and_kept_trials_preserve_all_files(self):
        for restored, kept in ((False, False), (True, True)):
            self.write_report(restored, kept)
            setup.schedule_cleanup(self.package, self.manifest, self.archive)
            with self.assertRaisesRegex(ValueError, 'Restoration must verify'):
                setup.finish_cleanup(self.owner)
            self.assertTrue((self.package / 'images/boot.img').is_file())
        self.write_report()
        setup.schedule_cleanup(self.package, self.manifest, self.archive)
        (self.package / 'state').mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, 'Unexpected compatibility file'):
            setup.finish_cleanup(self.owner)
        self.assertTrue((self.package / 'images/boot.img').is_file())

    def test_unknown_files_symlinks_and_modified_payloads_are_preserved(self):
        setup.schedule_cleanup(self.package, self.manifest, self.archive)
        unknown = self.package / 'owner-file'
        unknown.write_text('keep me')
        with self.assertRaisesRegex(ValueError, 'Unexpected compatibility file'):
            setup.finish_cleanup(self.owner)
        unknown.unlink()
        image = self.package / 'images/boot.img'
        image.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'bundle changed'):
            setup.finish_cleanup(self.owner)
        image.unlink()
        image.symlink_to(self.archive)
        with self.assertRaises(OSError):
            setup.finish_cleanup(self.owner)
        self.assertTrue(self.archive.is_file())

    def test_report_must_remain_durable_and_unchanged_before_deletion(self):
        setup.schedule_cleanup(self.package, self.manifest, self.archive)
        self.archive.write_bytes(b'changed report')
        with self.assertRaisesRegex(ValueError, 'report changed'):
            setup.finish_cleanup(self.owner)
        self.assertTrue((self.package / 'images/boot.img').is_file())

    def test_new_launcher_can_finish_cleanup_and_read_report_without_bundle(self):
        setup.schedule_cleanup(self.package, self.manifest, self.archive)
        args = mock.Mock(directory=self.package, release=None, archive=None, sha256=None, action='--report', keep_staged=False)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as exited:
            setup.launch_existing(args, mock.Mock())
        self.assertEqual(exited.exception.code, 0)
        self.assertFalse(self.package.exists())

    def test_abandoned_owned_downloads_are_cleaned_but_older_unknown_folders_stay(self):
        abandoned = self.owner / '.kernel-test-install-owned'
        abandoned.mkdir(mode=0o700)
        (abandoned / '.setup-owner').write_bytes(b'k2-kernel-test-download-v1\n')
        (abandoned / 'kernel-test.zip').write_bytes(b'partial download')
        for path in abandoned.iterdir():
            path.chmod(0o600)
        unknown = self.owner / '.kernel-test-install-older'
        unknown.mkdir(mode=0o700)
        with setup.launcher_lock(self.package):
            self.assertFalse(abandoned.exists())
            self.assertTrue(unknown.exists())
            with self.assertRaisesRegex(ValueError, 'Another compatibility'):
                with setup.launcher_lock(self.package):
                    self.fail('second operation entered')

    def test_recovery_state_defers_resumed_cleanup_until_report_retires_it(self):
        setup.schedule_cleanup(self.package, self.manifest, self.archive)
        for name in ('state', '.finished-state'):
            state = self.package / name
            state.mkdir(mode=0o700)
            setup.resume_cleanup(self.owner)
            self.assertTrue((self.package / 'images/boot.img').is_file())
            state.rmdir()
        setup.resume_cleanup(self.owner)
        self.assertFalse(self.package.exists())
