# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Native storage checks with synthetic trees and mount tables, without mounts."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'platform/rootfs/profiles/system/native/state-check.c'
DRIVER = r'''
#define K2_STATE_LIBRARY
#include "state-check.c"
int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "tree")) return !check_tree(argv[2], geteuid(), 0);
    if (argc == 4 && !strcmp(argv[1], "mounts")) {
        FILE *source = fopen(argv[3], "r");
        if (!source) return 2;
        int result = check_mounts(source, argv[2]); fclose(source); return !result;
    }
    return 2;
}
'''


class SystemStorage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compiler = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.compiler.cleanup)
        folder = Path(cls.compiler.name)
        (folder / 'driver.c').write_text(DRIVER)
        cls.driver = folder / 'check'
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
            '-I', str(SOURCE.parent), str(folder / 'driver.c'), '-o', str(cls.driver)], check=True)
        subprocess.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
            str(SOURCE), '-o', str(folder / 'production')], check=True)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name) / 'handoff'
        self.base.mkdir(mode=0o700)
        for name in ('platform', 'private'):
            (self.base / name).mkdir(mode=0o700)
        for name, data in {'platform/hostname': b'k2-unlocked\n', 'platform/schema': b'2\n',
            'private/root-password.sha512': b'$6$synthetic$' + b'A' * 86 + b'\n'}.items():
            path = self.base / name
            path.write_bytes(data)
            path.chmod(0o600)

    def check_tree(self):
        return subprocess.run([str(self.driver), 'tree', str(self.base)]).returncode == 0

    def check_mounts(self, text):
        path = Path(self.temporary.name) / 'mountinfo'
        path.write_text(text)
        return subprocess.run([str(self.driver), 'mounts', '/handoff', str(path)]).returncode == 0

    def mount_table(self, **changes):
        settings = dict(options='rw,nosuid,nodev', filesystem='ext4', super_options='rw,errors=remount-ro')
        settings.update(changes)
        roots = {'platform': 'platform', 'private': 'platform/private'}
        return ''.join(f'{index+20} 1 254:2 /.k2-unlocked/system/{roots[name]} /handoff/{name} '
            f'{settings["options"]} - {settings["filesystem"]} /dev/fixture {settings["super_options"]}\n'
            for index, name in enumerate(('platform', 'private')))

    def test_valid_tree_and_separate_writable_mounts(self):
        self.assertTrue(self.check_tree())
        self.assertTrue(self.check_mounts(self.mount_table()))
        self.assertTrue(self.check_mounts(self.mount_table(options='nosuid,rw,nodev')))

    def test_missing_stacked_read_only_or_wrong_filesystem_mount_is_rejected(self):
        text = self.mount_table()
        for changed in ('\n'.join(text.splitlines()[:-1]), text + text.splitlines()[0] + '\n',
            self.mount_table(options='ro,nosuid'), self.mount_table(super_options='ro'),
            self.mount_table(options='rw,ro'), self.mount_table(super_options='rw,ro'),
            text.replace('/.k2-unlocked/', '/'), self.mount_table(filesystem='tmpfs'), self.mount_table(filesystem='overlay')):
            with self.subTest(table=changed):
                self.assertFalse(self.check_mounts(changed))

    def test_directory_link_and_unsafe_permissions_are_rejected(self):
        folder = self.base / 'private'
        folder.chmod(0o755)
        self.assertFalse(self.check_tree())
        folder.chmod(0o700)
        other = folder.with_name('saved-secrets')
        folder.rename(other)
        folder.symlink_to(other, target_is_directory=True)
        self.assertFalse(self.check_tree())

    def test_shared_secret_links_and_bad_hash_or_schema_are_rejected(self):
        password = self.base / 'private/root-password.sha512'
        original = password.read_bytes()
        for value in (b'plaintext-password\n', original + b'extra', b'$6$salt$short\n', b'x' * 300):
            password.write_bytes(value)
            self.assertFalse(self.check_tree())
        password.write_bytes(original)
        password.chmod(0o644)
        self.assertFalse(self.check_tree())
        password.chmod(0o600)
        import os
        os.link(password, password.with_name('shared-link'))
        self.assertFalse(self.check_tree())
        password.with_name('shared-link').unlink()
        (self.base / 'platform/schema').write_bytes(b'1\n')
        self.assertFalse(self.check_tree())

    def test_hostname_must_be_a_single_safe_dns_label(self):
        hostname = self.base / 'platform/hostname'
        for value in (b'-host\n', b'host-\n', b'host\nextra\n', b'host\x00\n', b'host.example\n'):
            hostname.write_bytes(value)
            self.assertFalse(self.check_tree())
        hostname.write_bytes(b'K2Plus-1A2B\n')
        self.assertTrue(self.check_tree())
