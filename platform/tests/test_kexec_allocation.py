"""Actual ARM kexec-tools debug allocation records, without raw command lines."""
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'platform/update'), str(ROOT / 'shared')]
import firmware_handoff as handoff

FIXTURES = Path(__file__).with_name('fixtures') / 'kexec-allocation'
# Captured on the same Plus as the allocation records. No device identifiers.
RAM = ('40000000-41ffffff : System RAM\n'
       '42110000-421fffff : System RAM\n'
       '4224c000-5fffffff : System RAM\n')


def reserve_tree(size, extra=()):
    # The allocation auditor only reads the FDT reservation table.
    tree = bytearray(size)
    struct.pack_into('>I', tree, 16, 40)
    for offset, (address, length) in enumerate(((0x41900000, 0x700000),
                                                  (0x5c91f000, 0x177000), *extra)):
        struct.pack_into('>QQ', tree, 40 + 16 * offset, address, length)
    return tree


class AllocationTests(unittest.TestCase):
    def audit(self, name, *, tree=None, output=None, iomem=RAM):
        shapes = {'unsafe-small-old.txt': (26782, 5890408, 12109714),
                  'safe-full-current.txt': (77205, 5898912, 15586430),
                  'safe-matched-current.txt': (26782, 5898912, 16304059)}
        size, raw, initrd = shapes[name]
        handoff.audit_allocation((FIXTURES / name).read_bytes() if output is None else output,
                                 reserve_tree(size) if tree is None else tree, iomem, raw, initrd)

    def test_real_safe_full_and_matched_payload(self):
        self.audit('safe-full-current.txt')
        self.audit('safe-matched-current.txt')

    def test_real_smaller_old_secure_memory_overlap(self):
        with self.assertRaisesRegex(ValueError, 'reserved firmware RAM'):
            self.audit('unsafe-small-old.txt')

    def test_missing_conflicting_and_malformed_lines(self):
        name = 'safe-matched-current.txt'
        data = (FIXTURES / name).read_bytes()
        for invalid in (data.replace(b'nr_segments = 3', b'nr_segments = 4'),
                        data.replace(b'segment[0].mem   = 0x40008000', b''),
                        data + b'\nsegment[2].mem = 0x40000000\n',
                        data + b'\nsegment[2].mem = unknown\n',
                        data + b'\nKernel: address=unknown size=0x100\n'):
            with self.assertRaises(ValueError):
                self.audit(name, output=invalid)

    def test_full_workspace_and_extra_fdt_reservation(self):
        name = 'safe-matched-current.txt'
        data = (FIXTURES / name).read_bytes()
        # Kernel raw segment is clear, but its decompression workspace overlaps RAM reservation.
        with self.assertRaisesRegex(ValueError, 'reserved firmware RAM'):
            self.audit(name, tree=reserve_tree(26782, ((0x41200000, 0x1000),)))
        with self.assertRaisesRegex(ValueError, 'reserved firmware RAM'):
            self.audit(name, tree=reserve_tree(26782, ((0x431d9000, 0x1000),)))
        with self.assertRaisesRegex(ValueError, 'outside system RAM'):
            self.audit(name, iomem='40000000-41ffffff : System RAM\n')
        with self.assertRaises(ValueError):
            self.audit(name, output=data.replace(b'0x00f8c7bb', b'0x00f8c7bc'))

    def test_rejected_load_unloads_before_return(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'zImage').touch()
            (root / 'installer.cpio.gz').touch()
            handoff.start_upgrade_log(root)
            loaded = Mock(return_value=subprocess.CompletedProcess([], 0, b'invalid allocation private=not-logged'))
            with patch.object(handoff.subprocess, 'run', loaded), \
                    patch.object(handoff, 'loaded_kernel', side_effect=[True, True, False]), \
                    patch.object(Path, 'read_text', return_value=RAM):
                with self.assertRaisesRegex(ValueError, 'Incomplete ARM'):
                    handoff.load_kernel(root, reserve_tree(26782), ['private=not-logged'], root)
            text = (root / 'K2-upgrade.log').read_text()
            self.assertIn('allocation rejected', text)
            self.assertNotIn('private=not-logged', text)
            self.assertEqual(loaded.call_args_list[-1].args[0], ['kexec', '--unload'])

    def test_verified_load_retains_candidate_and_safe_log(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, size in [('zImage', 5898912), ('installer.cpio.gz', 16304059)]:
                with (root / name).open('wb') as stream:
                    stream.truncate(size)
            result = subprocess.CompletedProcess([], 0, (FIXTURES / 'safe-matched-current.txt').read_bytes())
            with patch.object(handoff.subprocess, 'run', return_value=result) as command, \
                    patch.object(handoff, 'loaded_kernel', return_value=True), \
                    patch.object(Path, 'read_text', return_value=RAM):
                handoff.load_kernel(root, reserve_tree(26782), ['private=not-logged'], root)
            command.assert_called_once()
            self.assertEqual(command.call_args.args[0][:3], ['kexec', '--debug', '--load'])

    def test_failed_unload_never_allows_execution(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'zImage').touch()
            (root / 'installer.cpio.gz').touch()
            result = subprocess.CompletedProcess([], 0, b'invalid allocation')
            with patch.object(handoff.subprocess, 'run', return_value=result), \
                    patch.object(handoff, 'loaded_kernel', side_effect=[True, True, True]), \
                    patch.object(Path, 'read_text', return_value=RAM):
                with self.assertRaisesRegex(ValueError, 'Could not verify rejected kernel was unloaded'):
                    handoff.load_kernel(root, reserve_tree(26782), [], root)


if __name__ == '__main__':
    unittest.main()
