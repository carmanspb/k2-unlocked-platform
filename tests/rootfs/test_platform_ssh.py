"""Real key generation and private-file handling; kernel mounts are stubbed."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class PlatformSSH(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keytool = os.environ.get('K2_TEST_DROPBEARKEY') or shutil.which('dropbearkey')
        if not cls.keytool:
            raise unittest.SkipTest('Set K2_TEST_DROPBEARKEY for real host-key preparation checks')
        cls.keytool = str(Path(cls.keytool).absolute())

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.runtime = self.base / 'run/k2-platform'
        self.secrets = self.runtime / 'storage/secrets'
        self.state = self.runtime / 'storage/state'
        for folder in (self.secrets, self.state, self.base / 'etc/k2-platform', self.base / 'root', self.base / 'bin'):
            folder.mkdir(parents=True, mode=0o700)
        (self.base / 'etc/k2-platform/image-profile').write_text('system\n')
        self.original_shadow = b'root:!:0:0:99999:7:::\nnobody:*:0:0:99999:7:::\n'
        (self.base / 'etc/shadow').write_bytes(self.original_shadow)
        self.password = subprocess.run(['openssl', 'passwd', '-6', '-stdin'],
            input=b'synthetic-platform-password\n', capture_output=True, check=True).stdout
        password = self.secrets / 'root-password.sha512'
        password.write_bytes(self.password)
        password.chmod(0o600)
        self.checker = self.base / 'check-state'
        self.checker.write_text('#!/bin/sh\n[ "${K2_FIXTURE_DENY_STATE:-0}" = 0 ]\n')
        self.checker.chmod(0o755)
        (self.base / 'bin/mount').write_text('#!/bin/sh\nprintf "%s\\n" "$*" >>"$K2_FIXTURE_MOUNT_LOG"\n')
        (self.base / 'bin/mountpoint').write_text('#!/bin/sh\nexit 1\n')
        (self.base / 'bin/umount').write_text('#!/bin/sh\nexit 0\n')
        for path in (self.base / 'bin').iterdir():
            path.chmod(0o755)
        source = (ROOT / 'services/platform/ssh-prepare').read_text()
        # The installed script has no UID, path or mount override.
        source = source.replace('export PATH=', 'export PATH=' + str(self.base / 'bin') + ':')
        source = source.replace('/etc/k2-platform', str(self.base / 'etc/k2-platform'))
        source = source.replace('/etc/shadow', str(self.base / 'etc/shadow'))
        source = source.replace(' /root', ' ' + str(self.base / 'root'))
        source = source.replace('/run/k2-platform', str(self.runtime))
        source = source.replace('/usr/libexec/k2-platform/state-check', str(self.checker))
        source = source.replace('/usr/bin/dropbearkey', self.keytool)
        source = source.replace('"$(id -u)" = 0', '"$(id -u)" = ' + str(os.geteuid()))
        source = source.replace('= 0:', '= ' + str(os.geteuid()) + ':')
        self.prepare = self.base / 'ssh-prepare'
        self.prepare.write_text(source)
        self.prepare.chmod(0o755)
        self.key = self.secrets / 'dropbear_ed25519_host_key'
        self.mount_log = self.base / 'mounts-requested'

    def run_prepare(self, **environment):
        return subprocess.run([str(self.prepare)], capture_output=True, timeout=20,
            env=dict(os.environ, K2_FIXTURE_MOUNT_LOG=str(self.mount_log), **environment))

    def test_real_key_is_reused_and_shadow_is_constructed_without_modifying_the_original(self):
        result = self.run_prepare()
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        first = hashlib.sha256(self.key.read_bytes()).digest()
        self.assertEqual(self.key.stat().st_mode & 0o7777, 0o600)
        self.assertEqual((self.base / 'etc/shadow').read_bytes(), self.original_shadow)
        self.assertIn(b'root:' + self.password.rstrip() + b':', (self.runtime / 'shadow').read_bytes())
        self.assertFalse((self.runtime / 'password').exists())
        home_file = self.state / 'root-home/preserved'
        home_file.write_text('existing root setting')
        self.assertEqual(self.run_prepare().returncode, 0)
        self.assertEqual(hashlib.sha256(self.key.read_bytes()).digest(), first)
        self.assertEqual(home_file.read_text(), 'existing root setting')
        self.assertIn('remount,bind,ro', self.mount_log.read_text())

    def test_failed_storage_check_does_not_generate_keys_or_prepare_shadow(self):
        self.assertNotEqual(self.run_prepare(K2_FIXTURE_DENY_STATE='1').returncode, 0)
        self.assertFalse(self.key.exists())
        self.assertFalse((self.runtime / 'shadow').exists())
        self.assertFalse(self.mount_log.exists())

    def test_existing_invalid_key_is_retained_instead_of_regenerated(self):
        self.key.write_bytes(b'invalid key fixture')
        self.key.chmod(0o600)
        self.assertNotEqual(self.run_prepare().returncode, 0)
        self.assertEqual(self.key.read_bytes(), b'invalid key fixture')
        self.assertFalse(self.mount_log.exists())

    def test_interrupted_dropbear_publication_keeps_the_same_key(self):
        self.assertEqual(self.run_prepare().returncode, 0)
        original = self.key.read_bytes()
        pending = self.key.with_name(self.key.name + '.tmp12345')
        os.link(self.key, pending)
        self.assertEqual(self.run_prepare().returncode, 0)
        self.assertFalse(pending.exists())
        self.assertEqual(self.key.read_bytes(), original)
        self.assertEqual(self.key.stat().st_nlink, 1)

    def test_key_symlink_and_unrecognised_temporary_names_are_rejected(self):
        sentinel = self.base / 'preserved'
        sentinel.write_bytes(b'preserved')
        self.key.symlink_to(sentinel)
        self.assertNotEqual(self.run_prepare().returncode, 0)
        self.assertEqual(sentinel.read_bytes(), b'preserved')
        self.key.unlink()
        bad = self.key.with_name(self.key.name + '.tmp-unrecognised')
        bad.write_bytes(b'preserved pending fixture')
        bad.chmod(0o600)
        self.assertNotEqual(self.run_prepare().returncode, 0)
        self.assertTrue(bad.exists())
