"""Test the RAM installer's configuration archive with a private UDISK fixture."""
import gzip
import os
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'platform/update'), str(ROOT / 'shared')]
import firmware_config as cfg
import firmware_handoff as handoff
import firmware_ram as ram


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
        self.merge = self.enterContext(patch.object(cfg.subprocess, 'run', return_value=Mock(returncode=0, stdout=b'')))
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
        storage, select, trial = Mock(), Mock(), Mock()
        self.install(storage, select, trial)
        select.assert_called_once_with('B')
        self.assertEqual(storage.write_and_verify.call_count, 2)
        trial.assert_called_once_with('A')
        self.assertTrue((self.udisk / '.k2-firmware-update/verified.json').is_file())
        self.assertFalse(self.camera.exists())
        self.assertFalse(self.printer.exists())
        self.assertEqual(len(list(self.backups.glob('config-firmware-*.tar.gz'))), 1)
        self.assertEqual(state.read_bytes(), b'{}')
        self.assertEqual(list(self.platform.iterdir()), [self.platform / 'private'])
        self.assertFalse((self.udisk / '.k2-unlocked/.provisioning-new').exists())

    def install(self, storage, select, trial):
        stage = self.udisk / '.k2-firmware-update'
        stage.mkdir(mode=0o700, exist_ok=True)
        storage.default_slot.return_value = 'B'
        target = dict(model='k2-plus', assembly='a' * 64, kernel='6.18', files={'boot.img': 'b' * 64, 'rootfs.ext4': 'c' * 64})
        with patch.object(ram, 'show'):
            ram.install(storage, stage, target, 'A', 'B', select, trial)

    def assert_refused_before_selection(self):
        storage, select, trial = Mock(), Mock(), Mock()
        with self.assertRaises((ValueError, OSError)):
            self.install(storage, select, trial)
        select.assert_not_called()
        storage.write_and_verify.assert_not_called()
        trial.assert_not_called()
        self.assertFalse((self.udisk / '.k2-firmware-update/pending.json').exists())
        self.assertTrue(self.camera.exists())

    def test_merge_failure_precedes_selection_and_partition_writes(self):
        self.merge.return_value.returncode = 1
        self.assert_refused_before_selection()
        self.assertEqual(self.printer.read_bytes(), b'printer')

    def test_merged_calibration_replaces_only_printer_defaults(self):
        old = b'old defaults\n#*# saved'
        new = b'new defaults\n#*# saved'
        self.printer.write_bytes(old)
        self.merge.return_value.stdout = new
        self.install(Mock(), Mock(), Mock())
        self.assertEqual(self.merge.call_args.kwargs['input'], old)
        self.assertEqual(self.merge.call_args.args[0][-1].name, 'K2Plus.cfg')
        self.assertEqual(self.printer.read_bytes(), new)
        self.assertEqual(stat.S_IMODE(self.printer.stat().st_mode), 0o660)
        self.assertFalse(self.camera.exists())
        with tarfile.open(next(self.backups.glob('*.tar.gz'))) as archive:
            self.assertEqual(archive.extractfile('config/printer.cfg').read(), old)

    def test_update_replays_only_known_choices_and_keeps_legacy_preferences(self):
        old = self.config / 'printer-overrides.cfg'
        old.write_bytes(b'[include cartographer.cfg] # custom\n# [include dxc2.cfg]\n[include old.cfg]\n')
        template = self.udisk / old.name
        template.write_bytes(b'# New\n[include dxc2.cfg]\n# [include cartographer.cfg]\n# [include future.cfg]\n')
        prefs = self.services / 'touchscreen-preferences.cfg'
        prefs.write_bytes(b'[preferences]\nfirst_run_complete = true\n')
        saved = cfg.backup(self.udisk)
        result = cfg.merge_overrides(self.udisk, saved, self.udisk)
        cfg.reset(self.udisk, saved, overrides=result)
        self.assertEqual(old.read_bytes(), b'# New\n# [include dxc2.cfg]\n[include cartographer.cfg]\n# [include future.cfg]\n')
        self.assertIn(b'first_run_complete = true', prefs.read_bytes())
        self.assertEqual(stat.S_IMODE(old.stat().st_mode), 0o660)

    def test_conflicting_selection_stops_before_firmware_write(self):
        (self.config / 'printer-overrides.cfg').write_bytes(b'[include dxc2.cfg]\n# [include dxc2.cfg]\n')
        (self.udisk / 'printer-overrides.cfg').write_bytes(b'# [include dxc2.cfg]\n')
        merge = cfg.merge_overrides
        with patch.object(cfg, 'merge_overrides', side_effect=lambda root, saved: merge(root, saved, self.udisk)):
            with self.assertRaisesRegex(ValueError, 'Ambiguous hardware selection'):
                self.install(Mock(), Mock(), Mock())
        self.assertFalse((self.udisk / '.k2-firmware-update/pending.json').exists())

    def test_hardware_choices_keep_new_comments_and_ignore_retired_settings(self):
        old = b'[include dxc2.cfg]\n[include micro-swiss-flowtech.cfg]\n[unknown]\nkey: value\n'
        new = b'# [include dxc2.cfg] # updated\n# [include micro-swiss-flowtech.cfg]\n'
        self.assertEqual(cfg.hardware_settings(old, new),
                         b'[include dxc2.cfg] # updated\n[include micro-swiss-flowtech.cfg]\n')

    def test_missing_platform_directory_rejected_before_handoff_and_writes(self):
        handoff.prepare_settings(self.udisk)
        self.platform.rename(self.platform.with_name('missing'))
        with self.assertRaises((ValueError, OSError)):
            handoff.prepare_settings(self.udisk)
        log = (self.udisk / 'K2-upgrade.log').read_text()
        self.assertIn('Stopped before restart', log)
        self.assertNotIn('Starting firmware upgrade', log)
        self.assertNotIn(str(self.udisk), log)
        self.assert_refused_before_selection()

    def test_conflicting_legacy_records_cannot_overwrite_reset_target(self):
        applied = self.platform / 'applied-firmware-version'
        applied.write_bytes(b'candidate-a\n')
        applied.chmod(0o600)
        pending = self.platform / 'reset-firmware-version'
        pending.symlink_to(self.camera)
        self.assert_refused_before_selection()
        self.assertTrue(pending.is_symlink())
        self.assertTrue(applied.exists())

    def test_validate_published_backup_and_live_tree_before_writes(self):
        backup = cfg.backup
        def corrupt_archive(udisk):
            saved = backup(udisk)
            (self.backups / saved[0]).write_bytes(b'damaged')
            return saved
        def change_settings(udisk):
            saved = backup(udisk)
            self.printer.write_bytes(b'new data')
            return saved
        for change in (corrupt_archive, change_settings):
            with patch.object(cfg, 'backup', side_effect=change):
                self.assert_refused_before_selection()

    def test_handoff_checked_before_backup_and_again_before_reset(self):
        marker = self.platform / 'update-handoff.json'
        marker.touch()
        with self.assertRaisesRegex(ValueError, 'handoff'):
            handoff.prepare_settings(self.udisk)
        with self.assertRaisesRegex(ValueError, 'handoff'):
            cfg.backup(self.udisk)
        self.assertEqual(list(self.backups.iterdir()), [])
        marker.unlink()
        saved = cfg.backup(self.udisk)
        marker.touch()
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


class CalibrationPacking(unittest.TestCase):
    def test_requires_target_service_and_both_profiles(self):
        import runpy
        entries = runpy.run_path(str(ROOT / 'platform/update/pack-firmware-ram.py'))['calibration_entries']
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            binary = root / 'usr/sbin/k2-application-settings'
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b'old')
            with self.assertRaisesRegex(ValueError, 'calibration-aware'):
                list(entries(root))
            binary.write_bytes(b'merge-printer')
            profiles = root / 'etc/k2-unlocked/defaults/klipper'
            profiles.mkdir(parents=True)
            (profiles / 'K2Plus.cfg').write_bytes(b'plus')
            with self.assertRaises(FileNotFoundError):
                list(entries(root))
            (profiles / 'K2Pro.cfg').write_bytes(b'pro')
            with self.assertRaises(FileNotFoundError):
                list(entries(root))
            (profiles / 'printer-overrides.cfg').write_bytes(b'overrides')
            self.assertEqual({name: data for name, _, data, _, _ in entries(root)},
                             {'installer/settings': b'merge-printer', 'installer/K2Plus.cfg': b'plus',
                              'installer/K2Pro.cfg': b'pro', 'installer/printer-overrides.cfg': b'overrides'})
