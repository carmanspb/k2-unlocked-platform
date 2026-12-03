"""Exercise storage handoff glue without host mounts, hostname changes or daemons."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class OpenRCStorage(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.runtime = self.base / 'runtime'
        self.helpers = self.base / 'helpers'
        for name in ('bin', 'helpers', 'etc/k2-unlocked', 'etc/chrony'):
            (self.base / name).mkdir(parents=True)
        for name in ('', 'storage', 'storage/platform', 'storage/private', 'storage/platform/network'):
            (self.runtime / name).mkdir(mode=0o700, exist_ok=True)
        (self.base / 'etc/k2-unlocked/image-profile').write_text('system\n')
        (self.base / 'etc/chrony/chrony.conf').write_text('pool example.invalid\n')
        self.runtime.chmod(0o755)
        self.setting('platform/hostname', b'k2-test\n')
        for name, text in {
            'storage-activate': '#!/bin/sh\n[ "${K2_DENY_ACTIVATION:-0}" = 0 ]\n',
            'state-check': '#!/bin/sh\n[ "${K2_DENY_STATE:-0}" = 0 ]\n',
            'prepare-application-storage': '#!/bin/sh\nexit 0\n',
        }.items():
            path = self.helpers / name
            path.write_text(text)
            path.chmod(0o755)
        hostname = self.base / 'bin/hostname'
        hostname.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >"$K2_HOSTNAME_LOG"\n')
        hostname.chmod(0o755)
        source = (ROOT / 'platform/services/platform/storage-prepare').read_text()
        source = source.replace('export PATH=', 'export PATH=' + str(self.base / 'bin') + ':')
        source = source.replace('/etc/k2-unlocked', str(self.base / 'etc/k2-unlocked'))
        source = source.replace('/etc/chrony', str(self.base / 'etc/chrony'))
        source = source.replace('/run/k2-unlocked', str(self.runtime))
        source = source.replace('/var/log/k2-unlocked', str(self.base / 'logs'))
        source = source.replace('/usr/libexec/k2-unlocked', str(self.helpers))
        source = source.replace('"$(id -u)" = 0', '"$(id -u)" = ' + str(os.geteuid()))
        source = source.replace('= 0:', '= ' + str(os.geteuid()) + ':')
        self.script = self.base / 'prepare'
        self.script.write_text(source)
        self.script.chmod(0o755)

    def setting(self, name, data):
        path = self.runtime / 'storage' / name
        path.write_bytes(data)
        path.chmod(0o600)
        return path

    def run_prepare(self, **environment):
        return subprocess.run([str(self.script)], capture_output=True, timeout=5,
            env=dict(os.environ, K2_HOSTNAME_LOG=str(self.base / 'hostname'), **environment))

    def test_missing_failed_or_untrusted_activation_blocks_configuration_import(self):
        self.setting('platform/network/interfaces', b'private-network-configuration\n')
        for environment in ({'K2_DENY_ACTIVATION': '1'}, {'K2_DENY_STATE': '1'}):
            result = self.run_prepare(**environment)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((self.runtime / 'interfaces').exists())
            self.assertFalse((self.base / 'hostname').exists())
            self.assertNotIn(b'private-network', result.stdout + result.stderr)
        hook = self.helpers / 'storage-activate'
        hook.chmod(0o777)
        self.assertNotEqual(self.run_prepare().returncode, 0)
        hook.unlink()
        self.assertNotEqual(self.run_prepare().returncode, 0)

    def test_standard_configuration_is_copied_privately_without_logging_secrets(self):
        interfaces = b'auto lo\niface lo inet loopback\n'
        secret = b'network={\n ssid="synthetic"\n psk="private-fixture"\n}\n'
        self.setting('platform/network/interfaces', interfaces)
        self.setting('platform/network/wpa_supplicant.conf', secret)
        result = self.run_prepare()
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual((self.runtime / 'interfaces').read_bytes(), interfaces)
        self.assertEqual((self.runtime / 'wpa_supplicant.conf').read_bytes(), secret)
        self.assertEqual((self.runtime / 'wpa_supplicant.conf').stat().st_mode & 0o7777, 0o600)
        self.assertNotIn(b'private-fixture', result.stdout + result.stderr)
        self.assertEqual((self.base / 'hostname').read_text(), 'k2-test\n')

    def test_missing_settings_use_loopback_and_packaged_time_defaults(self):
        self.assertEqual(self.run_prepare().returncode, 0)
        self.assertEqual((self.runtime / 'interfaces').read_text(), 'auto lo\niface lo inet loopback\n')
        self.assertEqual((self.runtime / 'chrony.conf').read_text(), 'pool example.invalid\n')
        self.assertFalse((self.runtime / 'wpa_supplicant.conf').exists())

    def test_unsafe_input_and_runtime_links_cannot_overwrite_other_files(self):
        setting = self.setting('platform/network/interfaces', b'configuration\n')
        setting.chmod(0o644)
        self.assertNotEqual(self.run_prepare().returncode, 0)
        setting.chmod(0o600)
        protected = self.base / 'protected'
        protected.write_bytes(b'preserved')
        destination = self.runtime / 'interfaces'
        destination.symlink_to(protected)
        self.assertNotEqual(self.run_prepare().returncode, 0)
        self.assertEqual(protected.read_bytes(), b'preserved')
        destination.unlink()
        setting.unlink()
        setting.symlink_to(protected)
        self.assertNotEqual(self.run_prepare().returncode, 0)
        self.assertEqual(protected.read_bytes(), b'preserved')


if __name__ == '__main__':
    unittest.main()
