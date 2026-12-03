# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Offline root handoff and image-format guards; no printer access."""
import importlib.util
import gzip
import hashlib
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('minimal_boot', ROOT / 'compatibility-check/developer/prepare-minimal-boot.py')
boot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(boot)


def tree(arguments, compatible=b'fixture,board\0'):
    def word(value):
        return struct.pack('>I', value)
    def node(name):
        data = name.encode() + b'\0'
        return word(1) + data + bytes(-len(data) % 4)
    def prop(index, value):
        return word(3) + word(len(value)) + word(index) + value + bytes(-len(value) % 4)
    strings = b'compatible\0bootargs\0stdout-path\0'
    structure = node('') + prop(0, compatible) + node('chosen')
    if arguments is not None:
        structure += prop(11, arguments)
    structure += prop(20, b'serial0:115200n8\0') + word(2) + word(2) + word(9)
    reservations = struct.pack('>4Q', 0x42000000, 0x100000, 0, 0)
    start = 40 + len(reservations)
    return (struct.pack('>10I', 0xd00dfeed, start + len(structure) + len(strings), start,
                        start + len(structure), 40, 17, 16, 0, len(strings), len(structure)) +
            reservations + structure + strings)


class MinimalBoot(unittest.TestCase):
    def test_private_metadata_requires_explicit_consent_before_reading_payloads(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            kernel, rootfs = root / 'kernel', root / 'rootfs'
            kernel.mkdir(); rootfs.mkdir()
            (kernel / 'manifest.json').write_text(json.dumps(dict(
                model='k2-plus', profile='minimal-ssh', linux='6.18.66', contains_printer_identity=False)))
            for fields in (
                dict(contains_printer_identity=True, contains_credentials=True, distributable=False),
                dict(contains_printer_identity=False, contains_credentials=True),
                dict(contains_printer_identity=False, distributable=False),
                dict(contains_printer_identity=1),
            ):
                with self.subTest(fields=fields):
                    (rootfs / 'manifest.json').write_text(json.dumps(dict(profile='k2-minimal-trial', **fields)))
                    with self.assertRaises(ValueError):
                        boot.build(SimpleNamespace(kernel=kernel, rootfs=rootfs, output=root / 'output'))
                    self.assertFalse((root / 'output').exists())

    def test_changed_payload_config_and_module_pair_cannot_publish_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            kernel, rootfs = root / 'kernel', root / 'rootfs'
            kernel.mkdir(); rootfs.mkdir()
            config = b'fixture-config\n'
            payloads = {'zImage': b'IKCFG_ST' + gzip.compress(config) + b'IKCFG_ED',
                        'kernel.config': config, 'k2-plus.dtb': tree(None), 'modules.tar': b'module-fixture'}
            files = {}
            for name, data in payloads.items():
                (kernel / name).write_bytes(data)
                files[name] = hashlib.sha256(data).hexdigest()
            km = dict(model='k2-plus', profile='minimal-ssh', linux='6.18.66', contains_printer_identity=False, files=files)
            (kernel / 'manifest.json').write_text(json.dumps(km))
            artifacts = {}
            for name in ('rootfs.tar', 'rootfs.squashfs'):
                (rootfs / name).write_bytes(b'fixture-rootfs')
                artifacts[name] = {'sha256': hashlib.sha256(b'fixture-rootfs').hexdigest()}
            rm = dict(profile='k2-minimal-trial', contains_printer_identity=False, artifacts=artifacts,
                      kernel_sha256=files['zImage'], modules_sha256='0' * 64)
            for key, name in (('trial_source_sha256', 'compatibility-check/runtime/minimal-linux/trial'),
                              ('network_source_sha256', 'compatibility-check/runtime/minimal-linux/network'),
                              ('dhcp_source_sha256', 'compatibility-check/runtime/minimal-linux/dhcp'),
                              ('slot_logger_source_sha256', 'compatibility-check/runtime/diagnostic/slotlog.c'),
                              ('builder_source_sha256', 'compatibility-check/developer/prepare-minimal-rootfs.py'),
                              ('extraction_source_sha256', 'compatibility-check/support/minimal-rootfs-common.py')):
                rm[key] = hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            (rootfs / 'manifest.json').write_text(json.dumps(rm))
            args = SimpleNamespace(kernel=kernel, rootfs=rootfs, output=root / 'output')
            with mock.patch.object(boot.policy, 'check_config'), self.assertRaisesRegex(ValueError, 'modules'):
                boot.build(args)
            # Even a manifest updated to match a substituted config cannot
            # override the configuration embedded in the kernel.
            (kernel / 'kernel.config').write_bytes(b'changed-config')
            km['files']['kernel.config'] = hashlib.sha256(b'changed-config').hexdigest()
            (kernel / 'manifest.json').write_text(json.dumps(km))
            with self.assertRaisesRegex(ValueError, 'embedded configuration'):
                boot.build(args)
            (rootfs / 'rootfs.tar').write_bytes(b'changed rootfs')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                boot.build(args)
            self.assertFalse(args.output.exists())

    def test_header_and_appended_tree_select_same_read_only_root_without_initramfs(self):
        for previous in (None, b'root=/dev/mmcblk0p6 rw rdinit=/init\0',
                         boot.COMMAND_LINE.encode() + b'\0'):
            with self.subTest(previous=previous):
                before = tree(previous)
                after = boot.tree_with_root(before)
                self.assertEqual(after[40:72], before[40:72])
                _, props, _ = boot.reader.tree_properties(after)
                self.assertEqual(props['/chosen', 'stdout-path'], b'serial0:115200n8\0')
                image = boot.prepare.boot_image(b'fixture-kernel', after, 'k2-plus',
                                                 command_line=boot.COMMAND_LINE)
                header = image[64:576].split(b'\0', 1)[0]
                self.assertEqual(header + b'\0', props['/chosen', 'bootargs'])
                words = header.decode().split()
                self.assertEqual([w for w in words if w.startswith('root=')], ['root=/dev/mmcblk0p7'])
                self.assertIn('ro', words)
                self.assertNotIn('rw', words)
                self.assertFalse(any(w.startswith('rdinit=') for w in words))
                self.assertEqual(struct.unpack_from('<I', image, 16)[0], 0)
                self.assertEqual(struct.unpack_from('<Q', image, 1652)[0], 0x42800000)

    def test_header_rejects_truncation_and_nonprintable_arguments(self):
        for value in ('', 'a' * 512, 'root=x\0rw', 'root=x\nrw', 'root=é'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                boot.prepare.boot_image(b'kernel', tree(None), 'k2-plus', command_line=value)
        with self.assertRaises(ValueError):
            boot.prepare.boot_image(b'kernel', tree(None), 'k2-plus', True, command_line='a' * 511)

    def test_wrong_model_profile_or_identity_is_rejected_before_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            kernel, rootfs = root / 'kernel', root / 'rootfs'
            kernel.mkdir(); rootfs.mkdir()
            (rootfs / 'manifest.json').write_text(json.dumps({'profile': 'k2-minimal-trial', 'contains_printer_identity': False}))
            for fields in ({'model': 'k2-pro'}, {'profile': 'diagnostic'}, {'contains_printer_identity': True}):
                manifest = dict(model='k2-plus', profile='minimal-ssh', linux='6.18.66', contains_printer_identity=False)
                manifest.update(fields)
                (kernel / 'manifest.json').write_text(json.dumps(manifest))
                with self.subTest(fields=fields), self.assertRaises(ValueError):
                    boot.build(SimpleNamespace(kernel=kernel, rootfs=rootfs, output=root / 'output'))
                self.assertFalse((root / 'output').exists())
