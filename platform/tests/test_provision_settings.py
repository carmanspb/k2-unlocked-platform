# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Boot provisioning against disposable filesystem fixtures."""
from importlib.machinery import SourceFileLoader
import importlib.util
import hashlib
import json
import tarfile
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
with patch.object(sys, 'path', [str(ROOT / 'platform/update'), str(ROOT / 'shared'), *sys.path]):
    import firmware_config

loader = SourceFileLoader('provision_settings', str(ROOT / 'platform/update/provision-settings'))
spec = importlib.util.spec_from_loader(loader.name, loader)
provisioning = importlib.util.module_from_spec(spec)
loader.exec_module(provisioning)


class ProvisionSettings(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.udisk = base / 'UDISK'
        self.image = base / 'image'
        self.runtime = base / 'run'
        for path in (self.udisk, self.image, self.runtime):
            path.mkdir()
        self.accounts = {name: os.getuid() for _, name in provisioning.COMPONENTS.values()}
        self.accounts['klipper'] = os.getuid()
        self.enterContext(patch.multiple(provisioning, ROOT_UID=os.getuid(), ROOT_GID=os.getgid()))
        self.enterContext(patch.object(provisioning.grp, 'getgrnam', return_value=SimpleNamespace(gr_gid=os.getgid())))
        for name in ('gcodes', 'timelapse'):
            (self.udisk / 'printer_data' / name).mkdir(parents=True)
        (self.image / 'firmware-version').write_text('candidate-a\n')
        (self.image / 'default-root.sha512').write_text('synthetic hash\n')
        files = {'klipper/models/k2-plus.cfg': '[include macros.cfg]\n', 'klipper/macros.cfg': '# shared\n'}
        files.update({name: '# fixture\n' for name in provisioning.COMPONENTS})
        for name, data in files.items():
            target = self.image / 'defaults' / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(data)
        self.base = self.udisk / '.k2-unlocked'
        self.platform = self.base / 'system/platform'
        self.config = self.base / 'printer_data/config'
        self.storage()
        (self.runtime / 'storage').mkdir()
        (self.runtime / 'storage/platform').symlink_to(self.platform)
        self.factory = self.platform / 'factory-model'
        provisioning.publish(self.factory, b'F008 CR0CN240319C13 0\n')

    def storage(self):
        provisioning.storage(self.udisk, self.image, self.runtime)

    def test_backup_directory_upgrades_permissions_in_place(self):
        provisioning.persistent_layout(self.udisk, self.base, self.accounts)
        backups = self.config / 'backups'
        backups.chmod(0o750)
        archive = backups / 'config-firmware.tar.gz'
        archive.write_bytes(b'earlier archive')

        for _ in range(2):
            provisioning.persistent_layout(self.udisk, self.base, self.accounts)

        self.assertEqual(backups.stat().st_mode & 0o7777, 0o3770)
        self.assertEqual(archive.read_bytes(), b'earlier archive')

    def test_developer_startup_creates_layout_without_deploying_defaults(self):
        (self.image / 'image-profile').write_text('system\n')
        (self.image / 'minimal-linux').write_text('minimal-linux\n')
        (self.udisk / 'printer_data/timelapse').rmdir()
        with (patch.multiple(provisioning, IMAGE=self.image, UDISK=self.udisk, RUNTIME=self.runtime),
              patch.object(provisioning.os, 'geteuid', return_value=0),
              patch.object(provisioning.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=os.getuid())),
              patch.object(provisioning.sys, 'argv', ['provision-settings', 'prepare-trial-storage']),
              patch.object(provisioning.subprocess, 'run')):
            provisioning.main()
            self.assertEqual({path.name for path in self.config.iterdir()}, {'backups'})
            self.assertEqual((self.config.parent / 'gcodes').resolve(), self.udisk / 'printer_data/gcodes')
            self.assertTrue((self.config.parent / 'timelapse').is_dir())
            logs = self.config.parent / 'logs'
            self.assertTrue(logs.is_dir())
            self.assertFalse(logs.is_symlink())
            self.assertEqual((logs / 'moonraker').stat().st_mode & 0o7777, 0o2770)
            config = self.config / 'printer.cfg'
            config.write_text('existing settings\n')
            provisioning.main()
            self.assertEqual(config.read_text(), 'existing settings\n')
        self.assertFalse((self.platform / 'applied-firmware-version').exists())

    def test_legacy_ram_log_link_becomes_a_persistent_directory(self):
        self.deploy()
        logs = self.config.parent / 'logs'
        for child in logs.iterdir():
            child.rmdir()
        logs.rmdir()
        logs.symlink_to('/var/log/k2-unlocked')
        self.deploy()
        archive = logs / 'moonraker/moonraker.log.1'
        archive.write_text('retained log')
        self.deploy()
        self.assertEqual(archive.read_text(), 'retained log')

    def deploy(self, trial=True):
        provisioning.provision(self.udisk, self.image, self.runtime,
                               lambda: b'creality,k2plus\0allwinner,sun8i-t113s\0', self.accounts,
                               running_slot=lambda: 'B', trial=lambda: trial)

    def reset_config(self):
        with patch.multiple(firmware_config, MOONRAKER_UID=os.getuid(), CONFIG_GID=os.getgid()):
            firmware_config.reset(self.udisk, firmware_config.backup(self.udisk))

    def check_reinstall(self, version):
        self.deploy()
        printer = self.config / 'printer.cfg'
        printer.write_text('# customized\n')
        self.reset_config()
        self.assertFalse(printer.exists())
        (self.image / 'firmware-version').write_text(version)
        self.storage()
        self.deploy(trial=False)
        self.assertEqual(printer.read_text(), '[include macros.cfg]\n')
        self.assertEqual((self.platform / 'applied-firmware-version').read_text(), version)
        printer.write_text('# new customization\n')
        self.deploy(trial=False)
        self.assertEqual(printer.read_text(), '# new customization\n')

    def test_ram_reinstall_same_version(self):
        self.check_reinstall('candidate-a\n')

    def test_ram_reinstall_new_version(self):
        self.check_reinstall('candidate-b\n')

    def test_ram_reset_rejects_invalid_version_before_deleting_settings(self):
        self.deploy()
        (self.platform / 'applied-firmware-version').write_bytes(b'')
        with self.assertRaisesRegex(ValueError, 'Invalid firmware version'):
            self.reset_config()
        self.assertTrue((self.config / 'printer.cfg').exists())

    def test_ram_reset_preserves_configuration_during_update(self):
        self.stage_update()
        with self.assertRaisesRegex(ValueError, 'handoff'):
            self.reset_config()
        self.assertTrue((self.config / 'printer.cfg').exists())
        self.assertEqual((self.platform / 'applied-firmware-version').read_text(), 'candidate-a\n')

    def stage_update(self, slot='B'):
        self.deploy()
        (self.image / 'firmware-version').write_text('candidate-b\n')
        (self.image / 'defaults/camera/camera.json').write_text('incoming camera\n')
        handoff = {'schema': 1, 'phase': 'trial-armed', 'manifest_sha256': '1' * 64,
                   'from_version': 'candidate-a', 'version': 'candidate-b', 'target_slot': slot,
                   'kernel_release': os.uname().release}
        provisioning.publish(self.platform / 'update-handoff.json', json.dumps(handoff).encode())

    def test_first_install_handoff_binds_defaults_to_the_trial_slot(self):
        handoff = {'schema': 1, 'phase': 'trial-armed', 'manifest_sha256': '1' * 64,
                   'from_version': None, 'version': 'candidate-a', 'target_slot': 'A',
                   'kernel_release': os.uname().release}
        path = self.platform / 'update-handoff.json'
        provisioning.publish(path, json.dumps(handoff).encode())
        with self.assertRaisesRegex(ValueError, 'does not match the booted firmware'):
            self.deploy()
        self.assertFalse((self.config / 'printer.cfg').exists())
        handoff['target_slot'] = 'B'
        provisioning.publish(path, json.dumps(handoff).encode())
        with self.assertRaisesRegex(ValueError, 'requires a one-time trial boot'):
            self.deploy(trial=False)
        self.assertFalse((self.config / 'printer.cfg').exists())
        self.deploy()
        self.assertTrue((self.config / 'printer.cfg').is_file())

    def test_matching_trial_updates_managed_configs_and_keeps_private_user_files(self):
        self.stage_update()
        (self.config / 'camera.json').write_text('previous edit\n')
        (self.config / 'custom.cfg').write_text('keep my settings\n')
        self.deploy()
        self.assertEqual((self.config / 'camera.json').read_text(), 'incoming camera\n')
        self.assertEqual((self.config / 'custom.cfg').read_text(), 'keep my settings\n')
        system = json.loads((self.platform / 'system.json').read_text())
        self.assertEqual(system['firmware_version'], 'candidate-b')
        (self.config / 'camera.json').write_text('new edit\n')
        self.deploy()
        self.assertEqual((self.config / 'camera.json').read_text(), 'new edit\n')

    def test_conflict_backup_reuses_the_snapshot_and_captures_later_edits(self):
        self.stage_update()
        camera = self.config / 'camera.json'
        camera.write_text('snapshot edit\n')
        update = self.base / 'update'
        snapshot = update / 'config-backup.tar'
        with tarfile.open(snapshot, 'w') as archive:
            archive.add(self.config, 'config', filter=lambda member: None if member.name == 'config/backups' else member)
        snapshot.chmod(0o600)
        digest = hashlib.sha256(snapshot.read_bytes()).hexdigest()
        handoff = json.loads((self.platform / 'update-handoff.json').read_text())
        provisioning.publish(update / 'request.json', json.dumps({
            'manifest_sha256': handoff['manifest_sha256'], 'version': handoff['version'],
            'slot': handoff['target_slot'], 'backup_sha256': digest,
        }).encode())
        provisioning.publish(update / 'config-backup.json', json.dumps({
            'sha256': digest, 'size': snapshot.stat().st_size,
        }).encode())
        printer = self.config / 'printer.cfg'
        printer.write_text('calibration changed after snapshot\n')
        self.deploy()
        archives = list((self.config / 'backups').glob('conflicts-*.tar'))
        self.assertEqual(len(archives), 1)
        self.assertEqual(archives[0].stat().st_mode & 0o777, 0o600)
        with tarfile.open(archives[0]) as archive:
            self.assertEqual(archive.getnames(), ['config/printer.cfg'])
            self.assertEqual(archive.extractfile('config/printer.cfg').read(),
                             b'calibration changed after snapshot\n')
        self.assertEqual(camera.read_text(), 'incoming camera\n')

    def test_wrong_slot_handoff_preserves_configs(self):
        self.stage_update(slot='A')
        (self.config / 'camera.json').write_text('previous edit\n')
        with self.assertRaisesRegex(ValueError, 'does not match'):
            self.deploy()
        self.assertEqual((self.config / 'camera.json').read_text(), 'previous edit\n')
        self.assertEqual((self.platform / 'applied-firmware-version').read_text(), 'candidate-a\n')

    def test_interrupted_update_retries_until_version_is_committed(self):
        self.stage_update()
        publish = provisioning.publish

        def fail_on_marker(path, *args, **kwargs):
            if path.name == 'applied-firmware-version':
                raise OSError('simulated disk failure')
            return publish(path, *args, **kwargs)

        with patch.object(provisioning, 'publish', side_effect=fail_on_marker):
            with self.assertRaisesRegex(OSError, 'disk failure'):
                self.deploy()
        self.assertEqual((self.platform / 'applied-firmware-version').read_text(), 'candidate-a\n')
        self.deploy()
        self.assertEqual((self.platform / 'applied-firmware-version').read_text(), 'candidate-b\n')

    def test_developer_staging_is_accepted_without_treating_existing_settings_as_fresh(self):
        staged = self.udisk / 'developer-UDISK'
        base = staged / '.k2-unlocked'
        wifi = base / 'system/platform/wifi'
        wifi.mkdir(parents=True, mode=0o700)
        for path in (base, base / 'system', wifi.parent):
            path.chmod(0o700)
        (wifi / 'profile').write_text('staged Wi-Fi')
        bundle = base / 'developer-boot'
        bundle.mkdir()
        (base / 'wifi-radio').mkdir(mode=0o700)
        (bundle / 'rootfs.ext4').write_text('staged image')

        provisioning.storage(staged, self.image, self.runtime)

        self.assertTrue((base / '.provisioning-new').is_file())
        self.assertEqual((wifi.parent / 'schema').read_text(), '2\n')
        self.assertEqual((wifi.parent / 'private/root-password.sha512').read_text(), 'synthetic hash\n')
        self.assertTrue((wifi.parent / 'private/ssh-bootstrap').is_file())
        self.assertEqual((wifi / 'profile').read_text(), 'staged Wi-Fi')
        self.assertEqual((bundle / 'rootfs.ext4').read_text(), 'staged image')

        existing = self.udisk / 'existing-UDISK'
        base = existing / '.k2-unlocked'
        system = base / 'system'
        system.mkdir(parents=True)
        config = base / 'printer_data/config'
        config.mkdir(parents=True)
        base.chmod(0o700)
        printer_config = config / 'printer.cfg'
        printer_config.write_text('existing settings')
        provisioning.storage(existing, self.image, self.runtime)
        self.assertFalse((base / '.provisioning-new').exists())
        self.assertFalse((system / 'platform/private/root-password.sha512').exists())
        self.assertEqual(printer_config.read_text(), 'existing settings')

    def test_manual_install_receipt_and_tools_allow_first_boot_initialization(self):
        staged = self.udisk / 'manual-install-UDISK'
        platform = staged / '.k2-unlocked/system/platform'
        receipt = platform / 'installation/receipt.json'
        receipt.parent.mkdir(parents=True, mode=0o700)
        for path in (platform.parent.parent, platform.parent, platform):
            path.chmod(0o700)
        receipt.write_text('{"schema":1,"phase":"installed"}')
        receipt.chmod(0o600)
        tools = staged / '.k2-unlocked/tools'
        tools.mkdir(mode=0o755)
        for name in ('k2-switch.py', 'k2-cleanup.py'):
            (tools / name).write_text('# fixture tool')
            (tools / name).chmod(0o644)
        provisioning.storage(staged, self.image, self.runtime)
        self.assertTrue((platform.parent.parent / '.provisioning-new').is_file())
        self.assertEqual((platform / 'private/root-password.sha512').read_text(), 'synthetic hash\n')
        self.assertEqual(receipt.read_text(), '{"schema":1,"phase":"installed"}')

    def test_first_boot_and_restart_keep_settings_and_saved_platform_state(self):
        self.deploy()
        self.assertEqual((self.config / 'printer.cfg').read_text(), '[include macros.cfg]\n')
        self.assertTrue((self.config / 'creality-bridge.json').is_file())
        self.assertTrue((self.config / 'backups').is_dir())
        self.assertTrue((self.base / 'update/pending').is_dir())
        self.assertTrue((self.base / 'printer_data/database').is_dir())
        self.assertEqual((self.base / 'printer_data/gcodes').readlink(), self.udisk / 'printer_data/gcodes')
        self.assertEqual((self.platform / 'applied-firmware-version').read_text(), 'candidate-a\n')
        self.assertEqual((self.runtime / 'web/current').readlink(), Path('/var/www/fluidd'))
        selection = self.platform / 'web-current'
        selection.unlink()
        selection.symlink_to('/var/www/mainsail')
        password = self.platform / 'private/root-password.sha512'
        password.write_text('user-changed\n')
        (self.config / 'printer.cfg').write_text('user-edited\n')
        self.storage()
        self.deploy()
        self.assertEqual(password.read_text(), 'user-changed\n')
        self.assertEqual((self.config / 'printer.cfg').read_text(), 'user-edited\n')
        self.assertEqual((self.runtime / 'web/current').readlink(), Path('/var/www/mainsail'))

    def test_unknown_board_missing_include_and_unapproved_version_stop_deployment(self):
        self.factory.write_text('F008 unqualified-board 0\n')
        with self.assertRaisesRegex(ValueError, 'Unsupported'):
            self.deploy()
        self.assertFalse(self.config.exists())
        self.factory.write_text('F008 CR0CN240319C13 0\n')
        macros = self.image / 'defaults/klipper/macros.cfg'
        macros.unlink()
        with self.assertRaisesRegex(ValueError, 'include'):
            self.deploy()
        self.assertFalse(self.config.exists())
        macros.write_text('# shared\n')
        self.deploy()
        (self.image / 'firmware-version').write_text('candidate-b\n')
        with self.assertRaisesRegex(ValueError, 'without an updater handoff'):
            self.deploy()
        self.assertEqual((self.platform / 'applied-firmware-version').read_text(), 'candidate-a\n')

    def test_interrupted_initial_deployment_is_retried_without_advancing_early(self):
        publish = provisioning.publish

        def interrupt(path, *args):
            if path.name == 'moonraker.conf':
                raise OSError('simulated interruption')
            publish(path, *args)

        with patch.object(provisioning, 'publish', side_effect=interrupt), self.assertRaises(OSError):
            self.deploy()
        self.assertFalse((self.platform / 'applied-firmware-version').exists())
        self.assertTrue((self.base / '.provisioning-new').is_file())
        self.deploy()
        self.assertTrue((self.config / 'moonraker.conf').is_file())
        self.assertFalse((self.base / '.provisioning-new').exists())
