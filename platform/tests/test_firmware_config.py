"""Test the RAM installer's configuration archive with a private UDISK fixture."""
import gzip
import os
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'platform/update'), str(ROOT / 'shared')]
import firmware_config as cfg


class ConfigBackup(unittest.TestCase):
    def setUp(self):
        self.udisk = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.udisk / '.k2-unlocked/printer_data/config'
        self.services = self.config / 'k2-unlocked-services'
        self.platform = self.udisk / '.k2-unlocked/system/platform'
        self.settings = self.platform / 'private/application-settings'
        self.settings.mkdir(parents=True)
        self.services.mkdir(parents=True)
        self.config.chmod(0o2770)
        self.backups = self.config / 'backups'
        self.printer = self.config / 'printer.cfg'
        self.printer.write_bytes(b'printer')
        self.camera = self.services / 'camera.cfg'
        self.camera.write_bytes(b'camera')
        self.enterContext(patch.multiple(cfg, MOONRAKER_UID=os.geteuid(), CONFIG_GID=self.config.stat().st_gid))

    def test_archives_all_active_files_and_keeps_secrets_and_older_backups(self):
        self.backups.mkdir()
        self.backups.chmod(0o3770)
        legacy = self.config.parent / 'backups'
        legacy.mkdir()
        keep = [self.services / 'Device.TK', self.config / '.moonraker.secrets',
                self.config / 'moonraker.secrets', self.backups / 'old.tar.gz', legacy / 'legacy.tar.gz',
                self.config.parent / 'state', self.backups / '.moonraker.conf.bkp',
                self.backups / 'printer-20261201_120000.cfg']
        for path in keep:
            path.write_bytes(b'private')
        (self.config / 'moonraker.conf').write_bytes(b'moonraker')
        saved = cfg.backup(self.udisk)
        archive = self.backups / saved[0]
        self.assertRegex(archive.name, r'^config-firmware-\d{8}-\d{6}-[0-9a-f]+\.tar\.gz$')
        self.assertEqual(stat.S_IMODE(archive.stat().st_mode), 0o640)
        self.assertEqual(archive.stat().st_gid, cfg.CONFIG_GID)
        self.assertEqual(self.printer.read_bytes(), b'printer')
        cfg.reset(self.udisk, saved)
        with tarfile.open(archive) as tar:
            self.assertEqual({m.name: tar.extractfile(m).read() for m in tar if m.isfile()}, {
                'config/printer.cfg': b'printer', 'config/moonraker.conf': b'moonraker',
                'config/k2-unlocked-services/camera.cfg': b'camera'})
        for path in keep:
            self.assertEqual(path.read_bytes(), b'private')
        self.assertFalse(self.printer.exists())
        self.assertFalse(self.camera.exists())

    def test_reset_with_scoped_settings_only(self):
        state = self.settings / 'printer.json'
        state.write_bytes(b'{}')
        saved = cfg.backup(self.udisk)
        cfg.reset(self.udisk, saved)
        self.assertFalse(self.camera.exists())
        self.assertFalse(self.printer.exists())
        self.assertTrue((self.backups / saved[0]).is_file())
        self.assertEqual(state.read_bytes(), b'{}')
        self.assertEqual(list(self.platform.iterdir()), [self.platform / 'private'])
        self.assertFalse((self.udisk / '.k2-unlocked/.provisioning-new').exists())

    def test_handoff_checked_before_backup_and_again_before_reset(self):
        handoff = self.platform / 'update-handoff.json'
        handoff.touch()
        with self.assertRaisesRegex(ValueError, 'handoff'):
            cfg.backup(self.udisk)
        self.assertEqual(list(self.backups.iterdir()), [])
        handoff.unlink()
        saved = cfg.backup(self.udisk)
        handoff.touch()
        with self.assertRaisesRegex(ValueError, 'handoff'):
            cfg.reset(self.udisk, saved)
        self.assertTrue(self.printer.exists())
        self.assertTrue(self.camera.exists())

    def test_rejects_symlinks_hardlinks_and_other_mounts(self):
        for path in (self.backups, self.config / 'untrusted'):
            path.symlink_to(self.services)
            with self.assertRaises((OSError, ValueError)):
                cfg.backup(self.udisk)
            path.unlink()
        with patch.object(cfg, 'mount_id', side_effect=['1', '2']), self.assertRaises(ValueError):
            cfg.backup(self.udisk)
        (self.config / 'linked.cfg').hardlink_to(self.printer)
        with self.assertRaises(ValueError):
            cfg.backup(self.udisk)
        self.assertEqual(self.printer.read_bytes(), b'printer')

    def test_rejects_unsafe_config_and_backup_permissions(self):
        with patch.object(cfg, 'CONFIG_GID', cfg.CONFIG_GID + 1), self.assertRaises(ValueError):
            cfg.backup(self.udisk)
        self.backups.mkdir()
        self.backups.chmod(0o770)
        with self.assertRaises(ValueError):
            cfg.backup(self.udisk)
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_guard_space_for_receipts(self):
        with patch.object(cfg.shutil, 'disk_usage') as usage:
            usage.return_value.free = 32 << 20
            with self.assertRaisesRegex(ValueError, 'Insufficient UDISK space'):
                cfg.backup(self.udisk)
        self.assertEqual(list(self.backups.iterdir()), [])
        self.assertTrue(self.printer.exists())

    def test_corrupt_trailer_never_publishes_or_resets(self):
        write = cfg.write_archive
        def corrupt(config, output):
            snapshot = write(config, output)
            output.truncate(output.tell() - 1)
            return snapshot
        with patch.object(cfg, 'write_archive', corrupt), self.assertRaises((gzip.BadGzipFile, EOFError)):
            cfg.backup(self.udisk)
        self.assertEqual(list(self.backups.iterdir()), [])
        self.assertTrue(self.camera.exists())

    def test_late_changes_prevent_any_removal(self):
        saved = cfg.backup(self.udisk)
        self.printer.write_bytes(b'new data')
        with self.assertRaisesRegex(ValueError, 'configuration changed'):
            cfg.reset(self.udisk, saved)
        self.assertTrue(self.camera.exists())
        saved = cfg.backup(self.udisk)
        (self.backups / saved[0]).write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'backup changed'):
            cfg.reset(self.udisk, saved)
        self.assertEqual(self.printer.read_bytes(), b'new data')
        self.assertTrue(self.camera.exists())

    def test_interrupted_reset_keeps_complete_archive(self):
        saved = cfg.backup(self.udisk)
        unlink = os.unlink
        def interrupted(name, **kwargs):
            if name == 'printer.cfg':
                raise OSError('power loss')
            unlink(name, **kwargs)
        with patch.object(os, 'unlink', interrupted), self.assertRaises(OSError):
            cfg.reset(self.udisk, saved)
        self.assertFalse(self.camera.exists())
        with tarfile.open(self.backups / saved[0]) as archive:
            self.assertEqual(archive.extractfile('config/k2-unlocked-services/camera.cfg').read(), b'camera')
            self.assertEqual(archive.extractfile('config/printer.cfg').read(), b'printer')
