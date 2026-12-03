# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Local trial artifact guards and the VM disk write-boundary verifier."""
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class MinimalTrial(unittest.TestCase):
    def test_versioned_trial_startup_guards_match_exact_kernel_release(self):
        assembly = load('minimal_trial_assembly', 'compatibility-check/developer/prepare-minimal-rootfs.py')
        policy = load('minimal_trial_policy', 'kernel/validate/minimal-kernel-profile.py')
        release = '6.18.66-k2unlocked-0.1.0-alpha.1-test'
        self.assertEqual(policy.manifest_kernel_release({'module_release': release}), release)
        for bad in (release.removesuffix('-test'), release + '-extra', release + '\n'):
            with self.assertRaisesRegex(ValueError, 'Unknown minimal kernel release'):
                policy.manifest_kernel_release({'module_release': bad})
        runtime = ROOT / 'compatibility-check/runtime/minimal-linux'
        init = ROOT / 'platform/rootfs/profiles/kernel-test/overlay/usr/sbin/k2-minimal-init'
        for path in (init, *(runtime / name for name in ('trial', 'network', 'dhcp', 'hardware-check', 'screen-status'))):
            with self.subTest(script=path.name):
                script = assembly.bind_kernel_release(path.read_bytes(), release)
                self.assertIn(f'[ "$(uname -r)" = {release} ]'.encode(), script)
                self.assertNotIn(b'6.18.66-k2-unlocked-minimal', script)

    def test_post_extraction_output_cannot_follow_skeleton_links_outside_tree(self):
        common = load('minimal_trial_common', 'compatibility-check/support/minimal-rootfs-common.py')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            tree, outside = root / 'tree', root / 'outside'
            tree.mkdir()
            outside.mkdir()
            (tree / 'usr').symlink_to(outside)
            with self.assertRaises(ValueError):
                common.safe_target(tree, 'usr/sbin/k2-slotlog')
            (tree / 'usr').unlink()
            (tree / 'usr').mkdir()
            self.assertEqual(common.safe_target(tree, 'usr/new-file'), tree / 'usr/new-file')
            (tree / 'usr/linked-file').symlink_to(outside / 'file')
            with self.assertRaises(ValueError):
                common.safe_target(tree, 'usr/linked-file')
            self.assertFalse((outside / 'file').exists())

    def test_profile_and_private_input_refusal_precedes_output_and_compilation(self):
        assembly = load('minimal_trial_assembly', 'compatibility-check/developer/prepare-minimal-rootfs.py')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            kernel, rootfs = root / 'kernel', root / 'rootfs'
            kernel.mkdir()
            rootfs.mkdir()
            for profile, identity in [('diagnostic', False), ('minimal-ssh', True)]:
                (kernel / 'manifest.json').write_text(json.dumps({'profile': profile, 'contains_printer_identity': identity}))
                (rootfs / 'manifest.json').write_text(json.dumps({'profile': 'k2-minimal-ssh', 'contains_printer_identity': False}))
                output = root / 'output'
                with mock.patch.object(assembly.subprocess, 'run') as run, self.assertRaises(ValueError):
                    assembly.build(SimpleNamespace(kernel=kernel, rootfs=rootfs, cc='must-not-run', output=output))
                run.assert_not_called()
                self.assertFalse(output.exists())

    def test_vm_verifier_detects_any_write_outside_log_records(self):
        vm = load('minimal_trial_vm', 'compatibility-check/developer/smoke-minimal-rootfs.py')
        with tempfile.TemporaryDirectory() as temporary:
            disk = Path(temporary) / 'disposable.img'
            disk.write_bytes(bytes(8192))
            before = vm.digest_outside_log(disk, 2048, 4096)
            with disk.open('r+b') as stream:
                stream.seek(3072)
                stream.write(b'allowed log fixture')
            self.assertEqual(before, vm.digest_outside_log(disk, 2048, 4096))
            with disk.open('r+b') as stream:
                stream.seek(6144)
                stream.write(b'protected rootfs fixture changed')
            self.assertNotEqual(before, vm.digest_outside_log(disk, 2048, 4096))
