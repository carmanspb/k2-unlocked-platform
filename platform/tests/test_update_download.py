# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise bounded staging against a disposable installer stream."""

import hashlib
import io
from pathlib import Path
import runpy
import stat
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "platform/update"), str(ROOT / "shared")]
from update_download import PAYLOADS, stage_release

CPIO = runpy.run_path(str(ROOT / "platform/update/pack-maintenance-initramfs.py"))["CPIO"]


class DownloadTests(unittest.TestCase):
    def test_verified_archive_publishes_only_signed_payloads(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary)
            (state / "pending").mkdir(mode=0o700)
            files = PAYLOADS | {"sw-description", "first-install-A.sh", "first-install-B.sh"}
            entries = [(name, stat.S_IFREG | 0o644, name.encode(), 0, 0) for name in sorted(files)]
            good = CPIO(entries)
            digest = hashlib.sha256(b"update-manifest.json").hexdigest()
            release = {"url": "https://example.test/firmware.img", "version": "1.3.0"}
            verifier = {"bounded": lambda path, _: path.read_bytes(), "MAX_MANIFEST": 4096,
                        "verify": lambda *args, **kwargs: {"version": "1.3.0"}}

            def stage(data):
                return stage_release(state, dict(release, size=len(data)), None, verifier, lambda _: None,
                                     open_response=lambda *args, **kwargs: io.BytesIO(data))

            for bad in (good[:-510], CPIO(entries + [("../escape", stat.S_IFREG | 0o644, b"x", 0, 0)])):
                with self.assertRaises(ValueError):
                    stage(bad)
                self.assertEqual(list((state / "pending").iterdir()), [])
            self.assertEqual(stage(good), digest)
            self.assertEqual({path.name for path in (state / "pending" / digest).iterdir()}, PAYLOADS)
            self.assertTrue(all(stat.S_IMODE(path.stat().st_mode) == 0o600
                                for path in (state / "pending" / digest).iterdir()))
            self.assertEqual(stage(good), digest)
