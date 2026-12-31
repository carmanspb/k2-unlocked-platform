# SPDX-License-Identifier: GPL-3.0-only
"""Manual cleanup and packaging regressions without printer or network access."""
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
FILES = runpy.run_path(str(ROOT / 'platform/slot-trial/installation_files.py'))
KERNEL = '6.18.66-k2unlocked-1.0.1'


class InstallationCleanup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.udisk = Path(self.temp.name)
        self.workspace = self.udisk / 'k2-unlocked/installation'
        self.package = self.workspace / 'package'
        self.package.mkdir(parents=True, mode=0o700)
        self.workspace.chmod(0o700)
        for name in FILES['PACKAGE_FILES']:
            (self.package / name).write_bytes(('fixture ' + name).encode())
            (self.package / name).chmod(0o600)
        licenses = self.package / 'licenses'
        licenses.mkdir(mode=0o700)
        (licenses / 'LICENSE').write_text('fixture license')
        (licenses / 'LICENSE').chmod(0o600)
        (self.workspace / 'setup.py').write_text('fixture setup')
        (self.workspace / 'setup.py').chmod(0o600)
        self.manifest = dict(kernel_release=KERNEL, files={name: hashlib.sha256((self.package / name).read_bytes()).hexdigest()
                                                         for name in ('boot.img', 'rootfs.ext4')})
        self.receipt, self.record = FILES['prepare'](self.udisk, self.package, self.manifest, 'B')
        FILES['installed'](self.receipt, self.record)
        self.layout = dict(normal_slot='B', running_slot='B')

    def cleanup(self):
        FILES['cleanup'](self.udisk, self.layout, 'root=/dev/mmcblk0p7', KERNEL)

    def test_explicit_cleanup_removes_workspace_and_preserves_permanent_data(self):
        permanent = self.udisk / '.k2-unlocked/system/platform/private'
        permanent.mkdir(mode=0o700)
        (permanent / 'ssh-key').write_text('private fixture')
        trial = self.udisk / '.k2-unlocked-minimal-trial'
        trial.mkdir(mode=0o700)
        self.cleanup()
        self.assertFalse(self.workspace.exists())
        self.assertFalse(trial.exists())
        self.assertEqual((permanent / 'ssh-key').read_text(), 'private fixture')
        receipt = FILES['load'](self.receipt)
        self.assertEqual(receipt['phase'], 'cleaned')
        self.assertEqual(receipt['kernel_release'], KERNEL)
        self.assertNotIn('files', receipt)
        self.cleanup()

    def test_slot_a_is_supported_and_trials_or_other_kernels_cannot_be_cleaned(self):
        record = dict(self.record, phase='installed', target_slot='A')
        FILES['save'](self.receipt, record)
        self.layout = dict(normal_slot='A', running_slot='B')
        with self.assertRaisesRegex(ValueError, 'default before cleaning'):
            self.cleanup()
        self.layout = dict(normal_slot='A', running_slot='A')
        with self.assertRaisesRegex(ValueError, 'Reboot normally'):
            FILES['cleanup'](self.udisk, self.layout, 'k2_dev_origin=B', KERNEL)
        with self.assertRaisesRegex(ValueError, 'installed kernel'):
            FILES['cleanup'](self.udisk, self.layout, '', 'other-kernel')
        self.cleanup()
        self.assertFalse(self.workspace.exists())

    def test_boot_journals_and_staged_updates_block_deletion(self):
        trial = self.udisk / '.k2-unlocked-minimal-trial'
        trial.mkdir(mode=0o700)
        (trial / 'boot-intent.json').write_text('pending')
        with self.assertRaisesRegex(ValueError, 'boot recovery is pending'):
            self.cleanup()
        (trial / 'boot-intent.json').unlink()
        trial.rmdir()
        pending = self.udisk / '.k2-unlocked/update/pending'
        pending.mkdir(mode=0o700, parents=True)
        pending.parent.chmod(0o700)
        (pending / 'payload').write_text('staged update')
        with self.assertRaisesRegex(ValueError, 'upgrade is staged'):
            self.cleanup()
        self.assertTrue((self.package / 'boot.img').exists())

    def test_unknown_changed_or_linked_files_are_never_deleted(self):
        unknown = self.package / 'user-file'
        unknown.write_text('keep')
        with self.assertRaisesRegex(ValueError, 'Unexpected installation file'):
            self.cleanup()
        unknown.unlink()
        image = self.package / 'boot.img'
        original = image.read_bytes()
        image.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'file changed'):
            self.cleanup()
        image.write_bytes(original)
        image.unlink()
        image.symlink_to(self.receipt)
        with self.assertRaises(OSError):
            self.cleanup()
        self.assertTrue(self.receipt.is_file())

    def test_cleanup_preserves_new_launcher_and_retires_old_receipt(self):
        launcher = self.workspace / 'setup.py'
        launcher.write_text('new launcher')
        self.cleanup()
        self.assertFalse(self.package.exists())
        self.assertEqual(launcher.read_text(), 'new launcher')
        self.assertEqual(FILES['load'](self.receipt)['phase'], 'cleaned')
        self.cleanup()
        self.assertEqual(launcher.read_text(), 'new launcher')

    def test_cleanup_retries_after_removing_package_with_new_launcher_retained(self):
        launcher = self.workspace / 'setup.py'
        launcher.write_text('new launcher')
        save = FILES['save']
        def interrupted(path, value):
            if value['phase'] == 'cleaned':
                raise OSError('simulated interruption')
            save(path, value)
        with patch.dict(FILES['cleanup'].__globals__, save=interrupted), self.assertRaises(OSError):
            self.cleanup()
        self.assertEqual(FILES['load'](self.receipt)['phase'], 'cleaning')
        self.assertFalse(self.package.exists())
        self.cleanup()
        self.assertEqual(launcher.read_text(), 'new launcher')
        self.assertEqual(FILES['load'](self.receipt)['phase'], 'cleaned')

    def test_modified_launcher_does_not_bypass_old_package_provenance(self):
        launcher = self.workspace / 'setup.py'
        launcher.write_text('new launcher')
        (self.package / 'boot.img').write_bytes(b'wrong old image')
        with self.assertRaisesRegex(ValueError, 'Installation file changed'):
            self.cleanup()
        self.assertTrue(self.package.exists())
        self.assertEqual(launcher.read_text(), 'new launcher')

    def test_interrupted_deletion_can_resume_after_package_files_are_removed(self):
        unlink = Path.unlink
        def interrupted(path, *args, **kwargs):
            result = unlink(path, *args, **kwargs)
            if path.name == 'boot.img':
                raise OSError('simulated interruption')
            return result
        with patch.object(Path, 'unlink', interrupted), self.assertRaises(OSError):
            self.cleanup()
        self.assertEqual(FILES['load'](self.receipt)['phase'], 'cleaning')
        self.cleanup()
        self.assertFalse(self.workspace.exists())

    def test_cleanup_resumes_if_workspace_was_removed_before_receipt_completion(self):
        save = FILES['save']
        def interrupted(path, value):
            if value['phase'] == 'cleaned':
                raise OSError('simulated interruption')
            save(path, value)
        with patch.dict(FILES['cleanup'].__globals__, save=interrupted), self.assertRaises(OSError):
            self.cleanup()
        self.assertFalse(self.workspace.exists())
        self.cleanup()
        self.assertEqual(FILES['load'](self.receipt)['phase'], 'cleaned')

    def test_incomplete_installation_is_kept_and_can_retry_the_same_package(self):
        FILES['save'](self.receipt, self.record)
        with self.assertRaisesRegex(ValueError, 'not complete'):
            self.cleanup()
        FILES['prepare'](self.udisk, self.package, self.manifest, 'B')
        self.assertTrue((self.package / 'rootfs.ext4').is_file())

    def test_active_workspace_and_update_locks_block_cleanup(self):
        with FILES['locked'](self.workspace), self.assertRaisesRegex(ValueError, 'Another installation'):
            self.cleanup()
        update = self.udisk / '.k2-unlocked/update'
        update.mkdir(mode=0o700)
        with FILES['locked'](update), self.assertRaisesRegex(ValueError, 'Another installation'):
            self.cleanup()
        self.assertTrue(self.package.exists())

    def test_packaged_cleanup_runs_without_a_support_directory(self):
        builder = runpy.run_path(str(ROOT / 'platform/build/support/installer_bundle.py'))
        script = self.udisk / 'standalone-cleanup.py'
        script.write_text(builder['cleanup_source']())
        result = subprocess.run([sys.executable, '-B', str(script), '--help'], check=True, capture_output=True, text=True)
        self.assertIn('Remove completed manual-installation downloads', result.stdout)
        installer = builder['installer_source']()
        self.assertIn('BUNDLED_CLEANUP_SOURCE', installer)
        self.assertIn('installation_files', installer)

    def test_discard_after_returning_to_original_slot_preserves_installed_images(self):
        original = dict(normal_slot='A', running_slot='A')
        with self.assertRaisesRegex(ValueError, 'default before cleaning'):
            FILES['cleanup'](self.udisk, self.layout, '', 'stock', discard=True)
        FILES['cleanup'](self.udisk, original, '', 'stock', discard=True)
        self.assertFalse(self.workspace.exists())
        self.assertEqual(FILES['load'](self.receipt)['phase'], 'cleaned')

    def test_abandoned_marked_downloads_are_removed_only_with_explicit_cleanup(self):
        path = self.workspace / '.download-fixture'
        path.mkdir(mode=0o700)
        (path / '.download-owner').write_bytes(FILES['DOWNLOAD_MARKER'])
        (path / '.download-owner').chmod(0o600)
        (path / 'partial.zip').write_bytes(b'partial')
        (path / 'partial.zip').chmod(0o600)
        self.assertTrue(path.exists())
        self.cleanup()
        self.assertFalse(path.exists())
