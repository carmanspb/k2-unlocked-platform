# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Execute the actual kernel root-policy helper on the host, without device I/O."""
import ctypes
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which('gcc'), 'native C compiler required')
class MinimalRootPolicy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        root = Path(cls.temporary.name)
        source = root / 'policy.c'
        source.write_text('''#include "k2-root-policy.h"
int allowed(int p,int v,unsigned int a,unsigned int b,const char*n,int r,const char*f)
{return k2_minimal_root_allowed(p,v,a,b,n,r,f);}
int init_allowed(const char*n){return k2_minimal_init_allowed(n);}
''')
        binary = root / 'policy.so'
        subprocess.run(['gcc', '-std=c11', '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror',
                        '-I', str(ROOT / 'kernel/drivers'), str(source), '-o', str(binary)], check=True)
        cls.library = ctypes.CDLL(str(binary))
        cls.library.allowed.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint,
                                       ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p]
        cls.library.init_allowed.argtypes = [ctypes.c_char_p]

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_physical_plus_permits_only_read_only_squashfs_on_inactive_b(self):
        self.assertEqual(self.library.allowed(1, 0, 179, 7, b'/dev/mmcblk0p7', 1, b'squashfs'), 1)
        cases = [(179, 6, b'/dev/mmcblk0p6', 1, b'squashfs'),
                 (179, 10, b'/dev/mmcblk0p10', 1, b'squashfs'),
                 (179, 7, b'/dev/mmcblk0p7', 0, b'squashfs'),
                 (179, 7, b'/dev/mmcblk0p7', 1, b'ext4'),
                 (179, 7, b'/dev/mmcblk0p6', 1, b'squashfs'),
                 (254, 7, b'/dev/vda7', 1, b'squashfs')]
        for args in cases:
            with self.subTest(args=args):
                self.assertEqual(self.library.allowed(1, 0, *args), 0)

    def test_vm_exception_does_not_extend_physical_or_unknown_board_scope(self):
        for name, minor in ((b'/dev/vda', 0), (b'/dev/vda7', 7)):
            self.assertEqual(self.library.allowed(0, 1, 254, minor, name, 1, b'squashfs'), 1)
            self.assertEqual(self.library.allowed(0, 0, 254, minor, name, 1, b'squashfs'), 0)
        self.assertEqual(self.library.allowed(0, 1, 254, 6, b'/dev/vda6', 1, b'squashfs'), 0)

    def test_stock_init_shell_and_missing_command_are_rejected(self):
        self.assertEqual(self.library.init_allowed(b'/usr/sbin/k2-minimal-init'), 1)
        for command in (b'/sbin/init', b'/bin/sh', b'/init', None):
            with self.subTest(command=command):
                self.assertEqual(self.library.init_allowed(command), 0)
