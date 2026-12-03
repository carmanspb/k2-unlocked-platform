# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Pure stock-Python paired image checks; no device or network access."""
import hashlib
import struct
import unittest

from test_minimal_boot import boot, tree


class PairedImage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = boot.pair_image
        kernel = bytearray(128)
        struct.pack_into('<III', kernel, 36, 0x016f2818, 0, len(kernel))
        dtb = tree(cls.policy.COMMAND_LINE.encode() + b'\0', b'creality,k2plus\0')
        combined = boot.prepare.append_linux_tree(bytes(kernel), dtb)
        cls.image = boot.prepare.boot_image(combined, boot.prepare.pad_bootloader_tree(dtb), 'k2-plus',
                                            command_line=cls.policy.COMMAND_LINE)
        cls.kernel = bytes(kernel)

    def test_matching_appended_and_separate_trees_and_exact_zimage_are_accepted(self):
        result = self.policy.validate(self.image)
        self.assertEqual(result['inactive_slot'], 'B')
        self.assertEqual(result['root_device'], '/dev/mmcblk0p7')
        self.assertEqual(result['zimage_sha256'], hashlib.sha256(self.kernel).hexdigest())

    def test_header_cannot_select_active_root_rw_initramfs_or_an_extra_root(self):
        for command in (self.policy.COMMAND_LINE.replace('mmcblk0p7', 'mmcblk0p6'),
                        self.policy.COMMAND_LINE.replace(' ro ', ' rw '),
                        self.policy.COMMAND_LINE + ' rdinit=/init',
                        self.policy.COMMAND_LINE + ' root=/dev/mmcblk0p6'):
            changed = bytearray(self.image)
            changed[64:576] = command.encode().ljust(512, b'\0')
            with self.subTest(command=command), self.assertRaises(ValueError):
                self.policy.validate(changed)

    def test_external_ramdisk_other_entry_fdt_address_or_corrupt_digest_is_rejected(self):
        for offset, fmt, value in ((16, '<I', 1), (12, '<I', 0x43000000),
                                   (1652, '<Q', 0x41800000), (576, '<I', 0)):
            changed = bytearray(self.image)
            struct.pack_into(fmt, changed, offset, value)
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                self.policy.validate(changed)

    def test_separate_tree_mismatch_and_unexpected_padding_are_rejected(self):
        length = struct.unpack_from('<I', self.image, 8)[0]
        separate = 2048 + ((length + 2047) // 2048) * 2048
        for position in (separate + self.image[separate:].index(b'serial0'), 2048 + length,
                         13 * 1024 * 1024):
            changed = bytearray(self.image)
            changed[position] ^= 1
            with self.subTest(position=position), self.assertRaises(ValueError):
                self.policy.validate(changed)

    def test_no_tree_or_different_root_in_both_tree_copies_is_rejected(self):
        for args in (None, self.policy.COMMAND_LINE.replace('mmcblk0p7', 'mmcblk0p6').encode() + b'\0'):
            dtb = tree(args, b'creality,k2plus\0')
            image = boot.prepare.boot_image(boot.prepare.append_linux_tree(self.kernel, dtb),
                                            boot.prepare.pad_bootloader_tree(dtb), 'k2-plus',
                                            command_line=self.policy.COMMAND_LINE)
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.policy.validate(image)
