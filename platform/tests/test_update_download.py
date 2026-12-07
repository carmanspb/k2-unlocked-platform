# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise bounded extraction against a disposable installer stream."""

import io
from pathlib import Path
import runpy
import stat
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "platform/update"), str(ROOT / "shared")]
from update_download import PAYLOADS, unpack

CPIO = runpy.run_path(str(ROOT / "platform/update/pack-maintenance-initramfs.py"))["CPIO"]


class DownloadTests(unittest.TestCase):
    def test_installer_extraction_keeps_only_payloads_with_private_modes(self):
        files = PAYLOADS | {"sw-description", "first-install-A.sh", "first-install-B.sh"}
        entries = [(name, stat.S_IFREG | 0o644, name.encode(), 0, 0) for name in sorted(files)]
        good = CPIO(entries)
        unsafe = CPIO(entries + [("../escape", stat.S_IFREG | 0o644, b"x", 0, 0)])
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary)
            for name, data, size in (("short", good[:-510], len(good)), ("unsafe", unsafe, len(unsafe))):
                with self.subTest(name=name):
                    destination = state / name
                    destination.mkdir()
                    with self.assertRaises(ValueError):
                        unpack(io.BytesIO(data), destination, size, lambda _: None)
            self.assertFalse((state / "escape").exists())

            destination = state / "valid"
            destination.mkdir()
            unpack(io.BytesIO(good), destination, len(good), lambda _: None)
            self.assertEqual({path.name for path in destination.iterdir()}, PAYLOADS)
            for path in destination.iterdir():
                self.assertEqual(path.read_bytes(), path.name.encode())
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
