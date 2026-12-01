"""Boot provisioning against disposable filesystem fixtures."""
from importlib.machinery import SourceFileLoader
import importlib.util
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
loader = SourceFileLoader('provision_settings', str(ROOT / 'services/platform/provision-settings'))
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

    def deploy(self):
        provisioning.provision(self.udisk, self.image, self.runtime,
                               lambda: b'creality,k2plus\0allwinner,sun8i-t113s\0', self.accounts)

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
