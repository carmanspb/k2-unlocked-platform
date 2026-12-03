# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Verify the trusted boundary before loading incoming maintenance code."""

import hashlib
import json
from pathlib import Path
import os
import runpy
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


TOOLS = Path(__file__).resolve().parents[2] / "platform/update"
BOOTSTRAP = runpy.run_path(str(TOOLS / "maintenance-bootstrap.py"))
CPIO = runpy.run_path(str(TOOLS / "pack-maintenance-initramfs.py"))["CPIO"]
FILES = {"maintenance_main.py": b"def apply(*args): pass\n", "maintenance_transaction.py": b"# fixture\n"}
MEMBERS = [(name, stat.S_IFREG | 0o644, data, 0, 0) for name, data in FILES.items()]


class MaintenanceBootstrap(unittest.TestCase):
    def test_init_hands_read_only_compatibility_root_to_sbin_init(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            newroot = root / "newroot"
            for name in ("dev", "proc", "sys", "sbin"):
                (newroot / name).mkdir(parents=True)
            (newroot / "sbin/init").touch(mode=0o700)
            (root / "cmdline").write_text(
                "root=/dev/mmcblk0p7 k2_compatibility=1 k2_compat_model=k2-plus\n")
            for command in ("mount", "switch_root"):
                stub = root / command
                stub.write_text('#!/bin/sh\nprintf "%s %s\\n" "${0##*/}" "$*"\n')
                stub.chmod(0o700)

            # Redirect PID 1's paths and device predicate to fixtures. The
            # boot-argument parser and mount/handoff decisions run as shipped.
            script = (TOOLS / "init").read_text()
            script = script.replace("export PATH=", 'export PATH="$TEST_ROOT":')
            script = script.replace("/usr/libexec/k2-unlocked/boot-arguments", '"$TEST_BOOT_ARGS"')
            script = script.replace("/proc/cmdline", '"$TEST_ROOT/cmdline"')
            script = script.replace('/newroot', '"$TEST_ROOT/newroot"')
            script = script.replace('[ -b "$boot_root" ]', '[ "$boot_root" = /dev/mmcblk0p7 ]')
            script = script.replace("trap stop EXIT", "trap 'exit 1' EXIT")
            completed = subprocess.run(
                ["sh", "-c", script], check=True, capture_output=True, text=True, timeout=5,
                env={**os.environ, "TEST_ROOT": directory,
                     "TEST_BOOT_ARGS": str(TOOLS / "boot-arguments")},
            )
            self.assertEqual(completed.stdout.splitlines(), [
                "mount -t devtmpfs -o nosuid devtmpfs /dev",
                "mount -t proc -o nosuid,nodev,noexec proc /proc",
                "mount -t sysfs -o nosuid,nodev,noexec sysfs /sys",
                f"mount -t squashfs -o ro,nosuid,nodev /dev/mmcblk0p7 {newroot}",
                *(f"mount --move /{name} {newroot / name}" for name in ("dev", "proc", "sys")),
                f"switch_root {newroot} /sbin/init",
            ])

    def test_ram_entry_stops_before_authentication_if_recovery_fails(self):
        main = BOOTSTRAP["main"]
        backend = Mock()
        backend.reconcile.side_effect = ValueError("unexpected boot environment")
        factory = Mock(return_value=backend)
        authenticate = Mock()
        report = Mock()
        with patch.dict(main.__globals__, {"mount_udisk": Mock(), "authenticate": authenticate,
                                           "report_bootstrap_failure": report}), \
             patch.dict(sys.modules, {"update_boot": SimpleNamespace(UpdateBoot=factory,
                                                                      boot_template=lambda: "template")}), \
             patch.object(sys, "path", sys.path.copy()), \
             patch("os.geteuid", return_value=0), \
             patch.object(Path, "read_text", return_value="root=/dev/mmcblk0p7 k2_maintenance=1"):
            with self.assertRaisesRegex(ValueError, "unexpected boot environment"):
                main()
        factory.assert_called_once_with(Path("/mnt/UDISK/.k2-unlocked/update"), "template")
        backend.reconcile.assert_called_once_with("B", "maintenance")
        authenticate.assert_not_called()
        report.assert_called_once_with(Path("/mnt/UDISK/.k2-unlocked/update"), "boot-request", "B")

    def test_rejected_signature_is_reported_after_reconciling_boot(self):
        main = BOOTSTRAP["main"]
        backend = Mock()
        report = Mock()
        authenticate = Mock(side_effect=ValueError("Installer manifest signature operation failed"))
        with patch.dict(main.__globals__, {"mount_udisk": Mock(), "authenticate": authenticate,
                                           "report_bootstrap_failure": report}), \
             patch.dict(sys.modules, {"update_boot": SimpleNamespace(UpdateBoot=lambda *args: backend,
                                                                      boot_template=lambda: "template")}), \
             patch.object(sys, "path", sys.path.copy()), \
             patch("os.geteuid", return_value=0), \
             patch.object(Path, "read_text", return_value="root=/dev/mmcblk0p7 k2_maintenance=1"), \
             patch.object(runpy, "run_path", return_value={}):
            with self.assertRaisesRegex(ValueError, "signature"):
                main()
        backend.reconcile.assert_called_once_with("B", "maintenance")
        report.assert_called_once_with(Path("/mnt/UDISK/.k2-unlocked/update"), "authenticate-installer", "B")

    def test_boot_slot_requires_unambiguous_maintenance_arguments(self):
        boot_slot = BOOTSTRAP["maintenance_slot"]
        self.assertEqual(boot_slot("root=/dev/mmcblk0p6 k2_maintenance=1"), "A")
        for cmdline in ("root=/dev/mmcblk0p7", "root=/dev/mmcblk0p14 k2_maintenance=1",
                        "root=/dev/mmcblk0p7 k2_maintenance=1 k2_maintenance=0",
                        "root=/dev/mmcblk0p6 root=/dev/mmcblk0p7 k2_maintenance=1"):
            with self.subTest(cmdline=cmdline), self.assertRaises(ValueError):
                boot_slot(cmdline)

    def test_only_complete_flat_runner_can_be_decoded(self):
        decode = BOOTSTRAP["decode_runner"]
        valid = CPIO(MEMBERS)
        self.assertEqual(decode(valid), FILES)
        for archive in (
            valid[:120],
            valid + b"trailing data",
            CPIO(MEMBERS[:1]),
            CPIO(MEMBERS + MEMBERS[:1]),
            CPIO(MEMBERS + [("../outside", stat.S_IFREG | 0o644, b"x", 0, 0)]),
            CPIO([("maintenance_main.py", stat.S_IFLNK | 0o777, b"/tmp/unsafe", 0, 0), MEMBERS[1]]),
        ):
            with self.subTest(archive=archive[:40]), self.assertRaises(ValueError):
                decode(archive)

    def test_bootstrap_binds_verified_payload_to_local_approval(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            update = root / ".k2-unlocked/update"
            manifest = b"approved manifest bytes"
            digest = hashlib.sha256(manifest).hexdigest()
            package = update / "pending" / digest
            package.mkdir(parents=True)
            for directory in (update.parent, update, package.parent, package):
                directory.chmod(0o700)
            trust = root / "public.pem"
            trust.touch()
            trust.chmod(0o644)
            runner = CPIO(MEMBERS)
            request = dict(schema=1, manifest_sha256=digest, from_version="1.0.0",
                           version="1.1.0", slot="B", backup_sha256="a" * 64)
            (update / "request.json").write_text(json.dumps(request))
            (update / "request.json").chmod(0o600)
            (package / "update-manifest.json").write_bytes(manifest)
            runner_path = package / "maintenance.cpio"
            runner_path.write_bytes(runner)
            verify = Mock(return_value={
                "version": "1.1.0", "supported_from": ["1.0.0"],
                "payloads": {"maintenance.cpio": {
                    "sha256": hashlib.sha256(runner).hexdigest(), "size": len(runner),
                }},
            })
            verifier = {"verify": verify, "bounded": lambda path, limit: path.read_bytes(),
                        "MAX_MANIFEST": 4096}
            authenticate = BOOTSTRAP["authenticate"]
            self.assertEqual(authenticate(update, trust, verifier), (request, package, FILES))
            verify.assert_called_once_with(package, trust, expected_manifest=manifest)
            runner_path.write_bytes(runner + b"x")
            with self.assertRaisesRegex(ValueError, "changed after verification"):
                authenticate(update, trust, verifier)
            verify.reset_mock()
            (package / "update-manifest.json").write_bytes(b"replacement manifest")
            with self.assertRaisesRegex(ValueError, "differs from the approved request"):
                authenticate(update, trust, verifier)
            verify.assert_not_called()
