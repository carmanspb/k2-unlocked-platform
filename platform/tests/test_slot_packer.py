# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Test real dynamically sized ext4 containers and standalone installer output."""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'platform/build/support'))
from installer_bundle import installer_source, switch_source, export_licenses
from slot_rootfs import build_slot_rootfs, MIB, verify_capacity, writable_capacity


class SlotPacker(unittest.TestCase):
    def test_standalone_help_without_support_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'k2-install.py'
            script.write_text(installer_source())
            for args in (['--help'], ['-h']):
                result = subprocess.run([sys.executable, script, *args], check=True, capture_output=True, text=True)
                self.assertIn('inactive A/B slot', result.stdout)
                for option in ('--boot-once', '--install'):
                    self.assertIn(option, result.stdout)
                self.assertNotIn('--switch', result.stdout)
            result = subprocess.run([sys.executable, script], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Installation stopped:', result.stderr)

    def test_standalone_switcher_help_without_package_files(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'k2-switch.py'
            script.write_text(switch_source())
            result = subprocess.run([sys.executable, script], check=True, capture_output=True, text=True)
            self.assertIn('--slot {A,B}', result.stdout)
            self.assertIn('--opposite', result.stdout)
            for options in (['--slot', 'C'], ['--slot', 'A', '--opposite']):
                result = subprocess.run([sys.executable, script, *options], capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)

    def test_standalone_installer_and_switcher_read_the_qualified_nvmem_flag(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            device = root / 'rtc'
            provider = device / 'nvmem3'
            provider.mkdir(parents=True)
            tree = device / 'of_node'
            tree.mkdir()
            (tree / 'compatible').write_bytes(b'allwinner,sun20i-d1-rtc\0allwinner,sun50i-r329-rtc\0')
            (tree / 'reg').write_bytes(bytes.fromhex('07090000 00000400'))
            board = root / 'compatible'
            bank = provider / 'nvmem'
            check = (
                'from pathlib import Path; import runpy, sys; '
                'root=Path(sys.argv[1]); tools=runpy.run_path(sys.argv[2]); '
                'tools=tools["installer_tools"]() if "installer_tools" in tools else tools; '
                'boot, _=tools["boot_tools"](root); reader=boot["read_rtc_flag"]; '
                'reader.__globals__.update(RTC_BOARD_COMPATIBLE=root/"compatible", RTC_FLAG=root/"rtc/flag"); '
                'print(reader())'
            )
            for name, source, model, value in (
                    ('k2-install.py', installer_source(), 'k2plus', 0),
                    ('k2-switch.py', switch_source(), 'k2pro', 0x5f)):
                with self.subTest(name=name):
                    script = root / name
                    script.write_text(source)
                    board.write_bytes(f'creality,{model}\0allwinner,sun8i-t113s\0'.encode())
                    bank.write_bytes(bytes(24) + value.to_bytes(4, 'little') + bytes(4))
                    result = subprocess.run([sys.executable, '-c', check, directory, str(script)],
                                            capture_output=True, text=True, check=True)
                    self.assertEqual(result.stdout.strip(), f'0x{value:x}')

    @unittest.skipUnless(all(shutil.which(tool) for tool in ('sqfstar', 'mke2fs', 'e2fsck', 'debugfs')), 'filesystem tools')
    def test_dynamic_overlay_and_license_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'LICENSE'
            source.write_text('fixture license')
            tar = root / 'root.tar'
            identity = root / 'build.json'
            identity.write_text('{"platform_version": "0.1.0"}')
            with tarfile.open(tar, 'w') as archive:
                archive.add(source, arcname='usr/share/licenses/fixture/LICENSE')
                archive.add(identity, arcname='etc/k2-unlocked/build.json')
            compiler = root / 'compiler'
            compiler.write_text('#!/bin/sh\nif [ "$1" = -dumpmachine ]; then echo arm-linux-musleabihf; exit; fi\n'
                                'while [ "$1" != -o ]; do shift; done\nprintf init > "$2"\nchmod 755 "$2"\n')
            compiler.chmod(0o700)
            image = root / 'rootfs.ext4'
            manifest = build_slot_rootfs(tar, image, compiler)
            self.assertTrue(manifest['writable_preallocated'])
            self.assertGreaterEqual(manifest['outer_free_bytes'], 8 * MIB)
            self.assertLess(manifest['outer_free_bytes'], 10 * MIB)
            self.assertGreater(manifest['writable_image_bytes'], 128 * MIB)
            self.assertEqual(image.stat().st_size, 300 * MIB)
            verify_capacity(image, manifest['writable_image_bytes'])
            subprocess.run(['debugfs', '-R', 'dump /writable.ext4 writable.ext4', image],
                           cwd=root, check=True, capture_output=True)
            writable = root / 'writable.ext4'
            stats = subprocess.check_output(['debugfs', '-R', 'stats', writable],
                                            stderr=subprocess.DEVNULL, text=True)
            inode_count = int(re.search(r'Inode count:\s+(\d+)', stats)[1])
            # mke2fs rounds the requested count to fit ext4 block groups.
            self.assertGreaterEqual(inode_count, 16_384)
            self.assertLess(inode_count, 16_512)
            journal = subprocess.check_output(['debugfs', '-R', 'stat <8>', writable],
                                              stderr=subprocess.DEVNULL, text=True)
            self.assertRegex(journal, r'Size:\s+4194304\b')
            self.assertEqual(manifest['writable_journal_bytes'], 4 * MIB)
            self.assertGreater(manifest['writable_fresh_free_bytes'], manifest['writable_image_bytes'] - 12 * MIB)
            record = subprocess.check_output(['debugfs', '-R', 'cat /k2-build.json', image],
                                             stderr=subprocess.DEVNULL, text=True)
            self.assertEqual(record, identity.read_text())
            licenses = root / 'licenses'
            export_licenses(tar, licenses)
            self.assertEqual((licenses / 'fixture/LICENSE').read_text(), 'fixture license')
            subprocess.run(['debugfs', '-w', '-R', 'punch /writable.ext4 2048 2048', image],
                           check=True, capture_output=True)
            with self.assertRaisesRegex(ValueError, 'Hole'):
                verify_capacity(image, manifest['writable_image_bytes'])

    @unittest.skipUnless(all(shutil.which(tool) for tool in ('sqfstar', 'mke2fs', 'e2fsck', 'debugfs')),
                         'filesystem tools')
    def test_preinstalled_overlay_preserves_apk_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'fixture'
            source.write_bytes(b'payload')
            base = root / 'base.tar'
            with tarfile.open(base, 'w') as archive:
                archive.add(source, arcname='platform')
            upper = root / 'layer'
            (upper / 'work').mkdir(parents=True, mode=0o700)
            (upper / 'upper').mkdir()
            source.rename(upper / 'upper/app')
            overlay = root / 'overlay.tar'
            with tarfile.open(overlay, 'w') as archive:
                archive.add(upper, arcname='.')
            compiler = root / 'cc'
            compiler.write_text('#!/bin/sh\nif [ "$1" = -dumpmachine ]; then echo arm-linux-musleabihf; exit; fi\n'
                                'while [ "$1" != -o ]; do shift; done\nprintf init > "$2"\n')
            compiler.chmod(0o700)
            image = root / 'slot'
            build_slot_rootfs(base, image, compiler, overlay)
            subprocess.run(['debugfs', '-R', 'dump /writable.ext4 inner', image],
                           cwd=root, check=True, capture_output=True)
            data = subprocess.check_output(['debugfs', '-R', 'cat /upper/app', root / 'inner'],
                                           stderr=subprocess.DEVNULL)
            self.assertEqual(data, b'payload')


    @unittest.skipUnless(all(shutil.which(tool) for tool in ('mke2fs', 'e2fsck')), 'filesystem tools')
    def test_actual_base_size_limits_writable_capacity(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            slot = work / 'slot'
            slot.mkdir()
            tiny = writable_capacity(slot, work)
            with (slot / 'base.squashfs').open('wb') as stream:
                for _ in range(110):
                    stream.write(b'x' * MIB)
            larger = writable_capacity(slot, work)
            self.assertGreater(tiny, larger)
            self.assertGreater(larger, 128 * MIB)
            self.assertLess(larger, 190 * MIB)
