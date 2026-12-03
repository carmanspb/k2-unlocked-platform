# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Qualify first-install handoff and readback on disposable slot files."""

import hashlib
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "platform/update"), str(ROOT / "shared")]
from first_install import finish, pair_storage, pair_transaction, preflight, verify_signature
from stock_dispatch import dispatch, verify_trial
from stock_qualification import load_qualification


class FirstInstallTests(unittest.TestCase):
    def test_stock_completion_rechecks_rtc_route_and_unchanged_default(self):
        backend = runpy.run_path(str(ROOT / "platform/services/platform/boot-selection"))
        template = "setenv bootargs root=${nand_root} ro"
        original = dict(bootcmd=backend["BOOT_COMMAND"], boot_normal=backend["NORMAL_ROUTE"],
                        boot_partition="bootA", root_partition="rootfsA", boot_fastboot="fastboot",
                        setargs_nand=template)
        environment = dict(original, boot_fastboot=backend["one_shot_route"](original, "B", "trial", template))
        digest = "a" * 64
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            for directory in (base / "system/platform", base / "update"):
                directory.mkdir(mode=0o700, parents=True)
            pair_transaction.save(base / "system/platform", "update-handoff.json",
                                  dict(target_slot="B", manifest_sha256=digest))
            pair_transaction.save(base / "update", "boot-request.json", dict(
                slot="B", mode="trial", environment_sha256=backend["environment_digest"](original)))
            verify_trial(base, "A", "B", digest, template, backend, environment, "0x5f")
            with self.assertRaisesRegex(ValueError, "approved one-time trial"):
                verify_trial(base, "A", "B", digest, template, backend, environment, "0x0")
            with self.assertRaisesRegex(ValueError, "Boot environment differs"):
                verify_trial(base, "A", "B", digest, template, backend,
                             dict(environment, unrelated="changed"), "0x5f")

    def test_recovery_qualification_requires_signed_exact_route_and_layout(self):
        import json
        partitions = {}
        start = 2048
        for label, (minor, size) in pair_storage.PAYLOADS.items():
            partitions[f"mmcblk0p{minor}"] = dict(label=label, dev=f"179:{minor}", partition=str(minor),
                                                  size=str(size // 512), start=str(start), ro="0")
            start += size // 512
        record = {"schema": 1, "boot_template": "setenv bootargs root=${nand_root} ro", "slot": "A",
                  "stock_version": "1.1.8.0", "partitions": partitions,
                  "evidence_sha256": "a" * 64, "trial_route_sha256": "b" * 64}
        content = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()
        signature = b"x" * 64
        verifier = Mock()
        inputs = {"record": content, "signature": signature}
        self.assertEqual(load_qualification("record", "signature", "key", lambda p, _: inputs[p],
                                            verify=verifier), record)
        verifier.assert_called_once_with(content, "key", signature)
        inputs["record"] = b'{"one_shot_qualified":true}'
        with self.assertRaisesRegex(ValueError, "Invalid stock recovery qualification"):
            load_qualification("record", "signature", "key", lambda p, _: inputs[p], verify=verifier)

    def test_launcher_requires_the_approved_outer_image_checksum(self):
        launcher = runpy.run_path(str(ROOT / "platform/update/stock-first-install"))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "fixture.img"
            image.write_bytes(b"known image")
            digest = hashlib.sha256(image.read_bytes()).hexdigest()
            verifier = {"descriptor": lambda path: path.open("rb")}
            staged = root / "verified.img"
            self.assertEqual(launcher["copy_image"](image, staged, digest, verifier), 11)
            self.assertEqual(staged.read_bytes(), image.read_bytes())
            with self.assertRaisesRegex(ValueError, "independently verified checksum"):
                launcher["copy_image"](image, root / "rejected.img", "0" * 64, verifier)

    def test_stock_callbacks_are_bound_to_one_approval_and_preflight(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime, update, platform = [root / name for name in ("runtime", "update", "platform")]
            for directory in (runtime, update, platform):
                directory.mkdir(mode=0o700)
            signed = b"approved manifest"
            pair_transaction.save(runtime, "approval.json", {
                "slot": "A", "manifest_sha256": hashlib.sha256(signed).hexdigest(),
            })
            manifest = {"version": "1.0.0", "target": {"model": "F008"},
                        "kernel": {"release": "6.18.66-k2"},
                        "payloads": {name: {"size": 16} for name in ("boot.img", "rootfs.ext4")}}
            verifier = {"bounded": Mock(return_value=signed), "MAX_MANIFEST": 4096,
                        "verify": Mock(return_value=manifest), "verify_boot_identity": Mock()}
            guard, arm, read = Mock(return_value="A"), Mock(), Mock()

            def hook(phase, slot="A"):
                dispatch(runtime, phase, slot, root, None, verifier, update, platform,
                         guard=guard, arm=arm, verify_block=read)

            with self.assertRaisesRegex(ValueError, "was not approved"):
                hook("preinst", "B")
            with self.assertRaises(FileNotFoundError):
                hook("postinst")
            hook("preinst")
            verifier["bounded"].return_value = b"replacement"
            with self.assertRaisesRegex(ValueError, "differs from the approved manifest"):
                hook("postinst")
            arm.assert_not_called()
            read.assert_not_called()
            verifier["bounded"].return_value = signed
            hook("postinst")
            self.assertEqual([call.args[0] for call in read.call_args_list], ["bootB", "rootfsB"])
            self.assertEqual(arm.call_args.args[:2], (update, "B"))

    def test_stock_retries_only_the_interrupted_installer_and_preserves_settings(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime, update, platform = [root / name for name in ("runtime", "update", "platform")]
            for directory in (runtime, update, platform):
                directory.mkdir(mode=0o700)
            config = root / "printer.cfg"
            config.write_bytes(b"existing calibration")
            backup = update / "config-backup.tar"
            backup.write_bytes(config.read_bytes())
            backup.chmod(0o600)
            saved = hashlib.sha256(backup.read_bytes()).hexdigest()
            signed = b"approved manifest"
            digest = hashlib.sha256(signed).hexdigest()
            manifest = {"version": "1.1.0", "supported_from": ["1.0.0"],
                        "target": {"model": "F008"}, "kernel": {"release": "6.18.66-k2"},
                        "payloads": {name: {"size": 16} for name in ("boot.img", "rootfs.ext4")}}
            pair_transaction.save(runtime, "approval.json", {
                "slot": "A", "manifest_sha256": digest, "recovery": True,
            })
            pair_transaction.save(update, "installed.json", {
                "version": "1.0.0", "slot": "B", "target": manifest["target"], "manifest_sha256": digest,
            })
            request = {"schema": 1, "slot": "B", "manifest_sha256": digest, "version": "1.1.0",
                       "from_version": "1.0.0", "backup_sha256": saved}
            pair_transaction.save(update, "request.json", dict(request, slot="A"))
            pair_transaction.save(update, "config-backup.json", {"sha256": saved, "size": backup.stat().st_size})
            verifier = {"bounded": Mock(return_value=signed), "MAX_MANIFEST": 4096,
                        "verify": Mock(return_value=manifest), "verify_boot_identity": Mock()}
            guard, arm, read = Mock(return_value="A"), Mock(), Mock()

            def hook(phase):
                dispatch(runtime, phase, "A", root, None, verifier, update, platform,
                         guard=guard, arm=arm, verify_block=read)

            with self.assertRaisesRegex(ValueError, "differs from the interrupted update"):
                hook("preinst")
            (update / "request.json").unlink()
            pair_transaction.save(update, "request.json", request)
            hook("preinst")
            backup.write_bytes(b"corrupted calibration")
            with self.assertRaisesRegex(ValueError, "Unsafe recovery settings backup"):
                hook("postinst")
            arm.assert_not_called()
            backup.write_bytes(config.read_bytes())
            hook("postinst")
            self.assertEqual(pair_transaction.load(platform, "update-handoff.json")["from_version"], "1.0.0")
            self.assertEqual(config.read_bytes(), b"existing calibration")
            self.assertEqual(backup.read_bytes(), config.read_bytes())
            self.assertEqual(arm.call_args.args[:2], (update, "B"))

    def test_both_payloads_must_read_back_before_the_trial_is_armed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state, platform = root / "update", root / "platform"
            state.mkdir(mode=0o700)
            platform.mkdir(mode=0o700)
            for label in ("bootA", "rootfsA", "bootB", "rootfsB"):
                (root / label).write_bytes(label.encode())
            signed = b"fixture manifest"
            payloads = {
                name: {"size": len(label), "sha256": hashlib.sha256(label.encode()).hexdigest()}
                for name, label in (("boot.img", "bootB"), ("rootfs.ext4", "rootfsB"))
            }
            manifest = {"version": "1.0.0", "target": {"model": "F008"},
                        "kernel": {"release": "6.18.66-k2"}, "payloads": payloads}
            verifier = {"bounded": Mock(return_value=signed), "MAX_MANIFEST": 4096,
                        "verify": Mock(return_value=manifest), "verify_boot_identity": Mock()}
            guard = Mock(return_value="A")
            boot = Mock()
            self.assertEqual(preflight(root, None, verifier, guard=guard), "A")
            verifier["verify"].assert_called_once_with(root, None, expected_manifest=signed,
                                                       signature_check=verify_signature)
            verifier["verify_boot_identity"].assert_called_once_with(root / "boot.img", manifest["kernel"])
            with patch.object(pair_storage, "block_open", side_effect=lambda label: os.open(root / label, os.O_RDONLY)):
                (root / "rootfsB").write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "readback differs"):
                    finish(root, None, verifier, state, platform, guard=guard, arm=boot)
                boot.assert_not_called()
                self.assertFalse((platform / "update-handoff.json").exists())
                (root / "rootfsB").write_bytes(b"rootfsB")
                finish(root, None, verifier, state, platform, guard=guard, arm=boot)
            boot.assert_called_once_with(state, "B")
            record = pair_transaction.load(platform, "update-handoff.json")
            self.assertEqual(record["target_slot"], "B")
            self.assertIsNone(record["from_version"])
            self.assertEqual((root / "bootA").read_bytes(), b"bootA")
            self.assertEqual((root / "rootfsA").read_bytes(), b"rootfsA")
