# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise the early-boot argument contract before any slot can be mounted."""

from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ENTRY = Path(__file__).resolve().parents[2] / "platform/update/boot-arguments"


class EarlyMaintenance(unittest.TestCase):
    def test_trusted_archive_includes_the_platform_writer_and_temporary_storage(self):
        packer = runpy.run_path(str(ENTRY.with_name("pack-maintenance-initramfs.py")))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime = root / "runtime"
            for name in ("bin/sh", "bin/mount", "bin/switch_root", "bin/cat", "bin/sleep",
                         "sbin/reboot", "usr/bin/python3", "usr/bin/openssl",
                         "usr/bin/fw_printenv", "usr/bin/fw_setenv"):
                executable = runtime / name
                executable.parent.mkdir(parents=True, exist_ok=True)
                executable.write_bytes(b"test stub")
                executable.chmod(0o755)
            config = runtime / "etc/k2-unlocked/fw_env.config"
            config.parent.mkdir(parents=True)
            config.write_text("/dev/mmcblk0p2 0x0 0x20000\n/dev/mmcblk0p3 0x0 0x20000\n")
            pillow = runtime / "usr/lib/python3.14/site-packages/PIL/__init__.py"
            pillow.parent.mkdir(parents=True)
            pillow.write_text("# fixture\n")
            verifier = root / "verifier"
            verifier.write_text("# verifier fixture\n")
            key = root / "trust"
            key.write_text("-----BEGIN PUBLIC KEY-----\nfixture\n")
            template = root / "template"
            template.write_text("setenv bootargs root=${nand_root} ro\n")
            archive = root / "trusted.cpio"
            packer["pack"](runtime, archive, verifier, key, template)
            contents = archive.read_bytes()
            for name in ("maintenance_storage.py", "maintenance_runtime.py", "update_boot.py",
                         "pair_storage.py", "pair_transaction.py",
                         "update_manifest.py", "maintenance-bootstrap.py", "splash.png",
                         "NotoSans-Regular.ttf", "Noto-LICENSE"):
                self.assertIn(f"usr/libexec/k2-unlocked/{name}\0".encode(), contents)
            self.assertIn(b"tmp\0", contents)
            self.assertIn(b"usr/libexec/k2-unlocked/boot-selection\0", contents)
            self.assertIn(b"etc/k2-unlocked/update-trust.pem\0", contents)
            self.assertIn(b"etc/k2-unlocked/boot-argument-template\0", contents)

    def run_request(self, *arguments):
        return subprocess.run(
            ["sh", "-c", '. "$1"; shift; read_boot_request "$@" || exit 1; '
             'printf "%s %s\\n" "$boot_mode" "$boot_root"', "test", str(ENTRY), *arguments],
            capture_output=True, text=True,
        )

    def test_normal_and_maintenance_routes_select_only_supported_slots(self):
        expected = {
            ("console=ttyS0", "root=/dev/mmcblk0p6"): "normal /dev/mmcblk0p6",
            ("k2_maintenance=1", "root=/dev/mmcblk0p7"): "maintenance /dev/mmcblk0p7",
            ("k2_update_trial=1", "root=/dev/mmcblk0p7"): "trial /dev/mmcblk0p7",
            ("k2_compatibility=1", "k2_compat_model=k2-plus", "root=/dev/mmcblk0p7"):
                "compatibility /dev/mmcblk0p7",
            ("k2_compat_model=k2-pro", "root=/dev/mmcblk0p6", "k2_compatibility=1"):
                "compatibility /dev/mmcblk0p6",
        }
        for args, output in expected.items():
            with self.subTest(args=args):
                process = self.run_request(*args)
                self.assertEqual(process.returncode, 0)
                self.assertEqual(process.stdout.strip(), output)

    def test_ambiguous_or_unsupported_requests_fail_closed(self):
        for args in (
            (),
            ("root=/dev/mmcblk0p14",),
            ("root=/dev/mmcblk0p6", "root=/dev/mmcblk0p7"),
            ("root=/dev/mmcblk0p7", "k2_maintenance=1", "k2_maintenance=1"),
            ("root=/dev/mmcblk0p7", "k2_maintenance=0"),
            ("root=/dev/mmcblk0p7", "k2_maintenance=1", "k2_update_trial=1"),
            ("root=/dev/mmcblk0p7", "k2_update_trial=1", "k2_update_trial=1"),
            ("root=/dev/mmcblk0p7", "k2_compatibility=1"),
            ("root=/dev/mmcblk0p7", "k2_compat_model=k2-plus"),
            ("root=/dev/mmcblk0p7", "k2_compatibility=1", "k2_compat_model=k2"),
            ("root=/dev/mmcblk0p7", "k2_compatibility=1", "k2_update_trial=1", "k2_compat_model=k2-plus"),
            ("root=/dev/mmcblk0p7", "k2_compatibility=1", "k2_compat_model=k2-plus", "k2_compat_model=k2-pro"),
        ):
            with self.subTest(args=args):
                process = self.run_request(*args)
                self.assertNotEqual(process.returncode, 0)
                self.assertEqual(process.stdout, "")

    def test_archive_contains_entry_and_rejects_links_outside_runtime(self):
        pack = runpy.run_path(str(ENTRY.with_name("pack-maintenance-initramfs.py")))["pack"]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime = root / "runtime"
            for name in ("bin/sh", "bin/mount", "bin/switch_root", "bin/cat", "bin/sleep",
                         "usr/libexec/k2-unlocked/maintenance-entry"):
                executable = runtime / name
                executable.parent.mkdir(parents=True, exist_ok=True)
                executable.write_bytes(b"test stub")
                executable.chmod(0o755)
            archive = root / "boot.cpio"
            pack(runtime, archive)
            self.assertTrue(archive.read_bytes().startswith(b"070701"))
            self.assertIn(b"usr/libexec/k2-unlocked/boot-arguments\0", archive.read_bytes())
            (runtime / "bin/escape").symlink_to("/tmp")
            with self.assertRaisesRegex(ValueError, "escapes runtime"):
                pack(runtime, root / "unexpected.cpio")
            self.assertFalse((root / "unexpected.cpio").exists())
