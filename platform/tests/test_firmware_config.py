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
        with patch.object(ram, 'screen'):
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

    def test_update_merges_all_managed_files_through_target_helper(self):
        for model, profile in [('k2-plus', 'K2Plus'), ('k2-pro', 'K2Pro')]:
            with self.subTest(model=model):
                old = self.config / 'printer-overrides.cfg'
                old.write_bytes(b'[include dxc2.cfg]\n[include micro-swiss-flowtech.cfg]\n'
                                b'[include cartographer.cfg]\n[external_rfid_reader]\nenabled: False\n'
                                b'[include custom.cfg]\n')
                geometry = self.config / 'cartographer.cfg'
                geometry.write_bytes(b'[cartographer]\nx_offset: 1\ny_offset: -17.95\n'
                                     b'[bed_mesh]\nmesh_min: 5, 10\nmesh_max: 280, 290\n')
                custom = self.config / 'custom.cfg'
                custom.write_bytes(b'archive only')
                nested = self.services / 'cartographer.cfg'
                nested.write_bytes(b'not a managed printer setting')
                prefs = self.services / 'touchscreen-preferences.cfg'
                prefs.write_bytes(b'[preferences]\nfirst_run_complete = true\n')
                preference = self.platform / 'firmware-channel'
                preference.write_bytes(b'alpha\n')
                migration = self.settings / 'printer.json'
                migration.write_bytes(b'{}')
                network = self.platform / 'network'
                network.mkdir(exist_ok=True)
                (network / 'interfaces').write_bytes(b'network')
                self.printer.write_bytes(b'old defaults\n#*# saved')
                inputs = {entry.name: entry.read_bytes() for entry in (self.printer, old, geometry)}
                outputs = {'printer.cfg': b'new defaults\n#*# saved',
                           'printer-overrides.cfg': b'[include dxc2.cfg]\n[include micro-swiss-flowtech.cfg]\n'
                               b'[include cartographer.cfg]\n[external_rfid_reader]\nenabled: False\n',
                           'cartographer.cfg': b'target defaults with retained geometry'}
                self.merge.reset_mock()
                def target_helper(args, **kwargs):
                    name = args[2]
                    self.assertEqual(args[1], '-merge-settings')
                    self.assertEqual(args[3], '-merge-template')
                    self.assertEqual(kwargs['input'], inputs[name])
                    expected = {'printer.cfg': profile + '.cfg',
                                'printer-overrides.cfg': 'printer-overrides.cfg',
                                'cartographer.cfg': 'cartographer-' + profile + '.cfg'}
                    self.assertEqual(args[4], self.udisk / expected[name])
                    return Mock(returncode=0, stdout=outputs[name])
                self.merge.side_effect = target_helper
                saved = cfg.backup(self.udisk)
                result = cfg.merge_settings(self.udisk, saved, model, self.udisk)
                self.assertEqual(result, outputs)
                self.assertEqual(self.merge.call_count, 3)
                cfg.reset(self.udisk, saved, result)
                self.assert_managed_reset(old, geometry, custom, nested, preference,
                                          migration, network, prefs, saved, inputs, outputs)

    def assert_managed_reset(self, old, geometry, custom, nested, preference,
                             migration, network, prefs, saved, inputs, outputs):
        for file in (self.printer, old, geometry):
            self.assertEqual(file.read_bytes(), outputs[file.name])
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o660)
        self.assertFalse(custom.exists())
        self.assertFalse(nested.exists())
        self.assertEqual(preference.read_bytes(), b'alpha\n')
        self.assertEqual(migration.read_bytes(), b'{}')
        self.assertEqual((network / 'interfaces').read_bytes(), b'network')
        self.assertIn(b'first_run_complete = true', prefs.read_bytes())
        with tarfile.open(self.backups / saved[0]) as archive:
            for name, data in inputs.items():
                self.assertEqual(archive.extractfile('config/' + name).read(), data)
            self.assertEqual(archive.extractfile('config/custom.cfg').read(), b'archive only')

    def test_full_upgrade_filters_and_preserves_timelapse_preferences(self):
        for old, expected in (
            (b'[timelapse]\nadd_opening = false # owner choice\noutput_fps=24\nshort_print_factor=2\n',
             b'[timelapse]\nadd_opening = false\noutput_fps = 24\n'),
            (b'[timelapse]\r\nadd_opening=true\r\nminimum_print_duration=0\r\n',
             b'[timelapse]\nadd_opening = true\nminimum_print_duration = 0\n'),
            (b'[timelapse]\noutput_fps=20\n# add_opening=false\n',
             b'[timelapse]\noutput_fps = 20\n'),
            (b'[timelapse]\nadd_opening=false\nadd_opening=true\noutput_fps=99\n',
             None),
            (b'[timelapse]\nadd_opening=no\n', None),
            (b'[timelapse]\nadd_opening=false\n[other]\nvalue=1\n', None),
            (b'[timelapse]\nlong_layer_interval=45\nfallback_frames=12\nmax_capture_mib=128\n'
             b'estimated_keyframe_kib=32\nunknown=unsafe\n',
             b'[timelapse]\nestimated_keyframe_kib = 32\nfallback_frames = 12\n'
             b'long_layer_interval = 45\nmax_capture_mib = 128\n'),
        ):
            with self.subTest(old=old):
                path = self.services / 'timelapse.cfg'
                path.write_bytes(old)
                # A same-named unrelated file must never receive the preserved values.
                unrelated = self.config / 'timelapse.cfg'
                unrelated.write_bytes(b'archive only')
                self.install(Mock(), Mock(), Mock())
                if expected is None:
                    self.assertFalse(path.exists())
                else:
                    self.assertEqual(path.read_bytes(), expected)
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o660)
                self.assertFalse(unrelated.exists())
                copies = []
                for backup in self.backups.glob('config-firmware-*.tar.gz'):
                    with tarfile.open(backup) as archive:
                        copies.append(archive.extractfile('config/k2-unlocked-services/timelapse.cfg').read())
                self.assertIn(old, copies)
                # The following subcase represents a separate upgrade request.
                for receipt in ('pending.json', 'verified.json'):
                    (self.udisk / '.k2-firmware-update' / receipt).unlink()

    def test_missing_timelapse_file_is_seeded_by_incoming_defaults(self):
        self.install(Mock(), Mock(), Mock())
        self.assertFalse((self.services / 'timelapse.cfg').exists())

    def test_full_upgrade_merges_print_watch_using_target_helper(self):
        path = self.services / 'print-watch.cfg'
        old = b'[print_watch]\nenabled=false\nfailed_print_enabled=true\nno_extrusion_enabled=bad\nthreshold=0.99\n'
        new = b'[print_watch]\nenabled=false\nfailed_print_enabled=true\nno_extrusion_enabled=false\nthreshold=0.75\n'
        path.write_bytes(old)
        unrelated = self.config / 'print-watch.cfg'
        unrelated.write_bytes(b'archive only')

        def helper(args, **kwargs):
            if args[2] == 'print-watch.cfg':
                self.assertEqual(args[-1], Path('/installer/print-watch.cfg'))
                self.assertEqual(kwargs['input'], old)
                return Mock(returncode=0, stdout=new)
            return Mock(returncode=0, stdout=b'')
        self.merge.side_effect = helper
        self.install(Mock(), Mock(), Mock())
        self.assertEqual(path.read_bytes(), new)
        self.assertFalse(unrelated.exists())
        with tarfile.open(next(self.backups.glob('*.tar.gz'))) as archive:
            self.assertEqual(archive.extractfile('config/k2-unlocked-services/print-watch.cfg').read(), old)

    def test_full_upgrade_missing_or_invalid_print_watch_uses_target_defaults(self):
        path = self.services / 'print-watch.cfg'
        path.write_bytes(b'[print_watch]\nenabled=bad\n')
        self.install(Mock(), Mock(), Mock())
        self.assertFalse(path.exists())

    def test_full_upgrade_merges_bridge_preferences_without_touching_registration(self):
        path = self.services / 'creality-bridge.cfg'
        old = b'[cloud]\nregion=cn\nfile_previews=false\n'
        new = b'[bridge]\nstate_directory=/target/private\n[cloud]\nregion=cn\nfile_previews=false\n'
        path.write_bytes(old)
        private = self.platform.parent / 'creality-bridge-state'
        private.mkdir(mode=0o700)
        secret = private / 'cloud-credentials.json'
        secret.write_bytes(b'synthetic secret')
        modes = private / 'bridge-modes.json'
        modes.write_bytes(b'{"print_enabled":true,"cloud_enabled":true}')
        for entry in (secret, modes):
            entry.chmod(0o600)
        key = self.services / 'Device.TK'
        key.write_bytes(b'synthetic pending key')

        def helper(args, **kwargs):
            if args[2] == 'creality-bridge.cfg':
                self.assertEqual(args[-1], Path('/installer/creality-bridge.cfg'))
                self.assertEqual(kwargs['input'], old)
                return Mock(returncode=0, stdout=new)
            return Mock(returncode=0, stdout=b'')
        self.merge.side_effect = helper
        self.install(Mock(), Mock(), Mock())
        self.assertEqual(path.read_bytes(), new)
        self.assertEqual(secret.read_bytes(), b'synthetic secret')
        self.assertEqual(stat.S_IMODE(secret.stat().st_mode), 0o600)
        self.assertEqual(modes.read_bytes(), b'{"print_enabled":true,"cloud_enabled":true}')
        self.assertEqual(key.read_bytes(), b'synthetic pending key')
        with tarfile.open(next(self.backups.glob('*.tar.gz'))) as archive:
            self.assertEqual(archive.extractfile('config/k2-unlocked-services/creality-bridge.cfg').read(), old)
            self.assertFalse(any(item.endswith(('Device.TK', 'cloud-credentials.json', 'bridge-modes.json'))
                                 for item in archive.getnames()))

    def test_unavailable_managed_merge_stops_before_firmware_write(self):
        (self.config / 'printer-overrides.cfg').write_bytes(b'[include dxc2.cfg]\n')
        self.merge.side_effect = [Mock(returncode=0, stdout=b''), Mock(returncode=1, stdout=b'')]
        self.assert_refused_before_selection()
        self.assertTrue((self.config / 'printer-overrides.cfg').exists())

    def test_empty_merge_output_reprovisions_defaults_and_missing_files_are_not_sent(self):
        old = self.config / 'printer-overrides.cfg'
        old.write_bytes(b'[include unknown.cfg]\n')
        saved = cfg.backup(self.udisk)
        self.merge.return_value.stdout = b''
        result = cfg.merge_settings(self.udisk, saved, 'k2-plus', self.udisk)
        self.assertEqual(result, {})
        self.assertEqual([call.args[0][2] for call in self.merge.call_args_list],
                         ['printer.cfg', 'printer-overrides.cfg'])
        cfg.reset(self.udisk, saved, result)
        self.assertFalse(old.exists())
        self.assertFalse(self.printer.exists())

    def test_unrecognized_merge_result_cannot_reset_config(self):
        saved = cfg.backup(self.udisk)
        with self.assertRaisesRegex(ValueError, 'Unexpected merged printer settings'):
            cfg.reset(self.udisk, saved, {'camera.cfg': b'unexpected'})
        self.assertTrue(self.camera.exists())
        self.assertTrue(self.printer.exists())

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
    def test_requires_target_service_and_all_managed_templates(self):
        import runpy
        entries = runpy.run_path(str(ROOT / 'platform/update/pack-firmware-ram.py'))['calibration_entries']
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            binary = root / 'usr/sbin/k2-application-settings'
            binary.parent.mkdir(parents=True)
            for old in (b'old', b'merge-printer', b'merge-settings', b'merge-template'):
                binary.write_bytes(old)
                with self.assertRaisesRegex(ValueError, 'managed-settings-aware'):
                    list(entries(root))
            helper = b'merge-printer merge-settings merge-template cartographer.cfg or print-watch.cfg; also creality-bridge.cfg'
            binary.write_bytes(helper)
            profiles = root / 'etc/k2-unlocked/defaults/klipper'
            profiles.mkdir(parents=True)
            names = ('K2Plus.cfg', 'K2Pro.cfg', 'printer-overrides.cfg',
                     'cartographer-K2Plus.cfg', 'cartographer-K2Pro.cfg')
            for name in names:
                with self.assertRaises(FileNotFoundError):
                    list(entries(root))
                (profiles / name).write_bytes(name.encode())
            print_watch = root / 'etc/k2-unlocked/defaults/print-watch/print-watch.cfg'
            print_watch.parent.mkdir()
            with self.assertRaises(FileNotFoundError):
                list(entries(root))
            print_watch.write_bytes(b'target print watch defaults')
            bridge = root / 'etc/k2-unlocked/defaults/creality-bridge/creality-bridge.cfg'
            bridge.parent.mkdir()
            with self.assertRaises(FileNotFoundError):
                list(entries(root))
            bridge.write_bytes(b'target bridge defaults')
            self.assertEqual({name: data for name, _, data, _, _ in entries(root)},
                             {'installer/settings': helper, 'installer/print-watch.cfg': b'target print watch defaults',
                              'installer/creality-bridge.cfg': b'target bridge defaults',
                              **{'installer/' + name: name.encode() for name in names}})
            (profiles / names[-1]).write_bytes(b'#*# saved')
            with self.assertRaisesRegex(ValueError, 'Invalid printer template'):
                list(entries(root))

    def test_actual_updater_member_verification_rejects_stale_migration(self):
        import runpy
        verify = runpy.run_path(str(ROOT / 'platform/update/verify-firmware-updater.py'))['verify_migration']
        files = {'installer/' + name: (ROOT / 'platform/update' / name).read_bytes()
                 for name in ('firmware_config.py', 'firmware_ram.py')}
        files['installer/settings'] = b'merge-settings merge-template cartographer.cfg or print-watch.cfg; also creality-bridge.cfg'
        for name in ('K2Plus.cfg', 'K2Pro.cfg', 'printer-overrides.cfg',
                     'cartographer-K2Plus.cfg', 'cartographer-K2Pro.cfg', 'print-watch.cfg', 'creality-bridge.cfg'):
            files['installer/' + name] = b'target template'
        verify(files)
        for name in ('installer/firmware_config.py', 'installer/firmware_ram.py'):
            with self.subTest(stale=name), self.assertRaisesRegex(ValueError, 'stale migration source'):
                verify({**files, name: b'old source'})
        with self.assertRaisesRegex(ValueError, 'managed-settings-aware'):
            verify({**files, 'installer/settings': b'merge-printer'})
        with self.assertRaisesRegex(ValueError, 'invalid settings template'):
            verify({**files, 'installer/cartographer-K2Pro.cfg': b''})
