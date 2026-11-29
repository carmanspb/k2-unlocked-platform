"""Baseline privacy, missing evidence and comparison semantics."""
import importlib.util
from pathlib import Path
import unittest
import struct

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('baseline_test', ROOT / 'kernel-test/baseline.py')
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)


class StockFixture:
    def __init__(self):
        self.reads = []
        self.commands = []

    def read(self, path, limit=4096, binary=False):
        self.reads.append(path)
        values = {'/proc/device-tree/model': 'Fixture printer',
                  '/proc/device-tree/compatible': b'fixture,board\0',
                  '/proc/sys/kernel/osrelease': 'fixture-kernel',
                  '/proc/sys/kernel/random/boot_id': 'fixture-boot',
                  '/sys/devices/system/cpu/online': '0-1',
                  '/sys/devices/system/clocksource/clocksource0/current_clocksource': 'arch_sys_counter',
                  '/proc/cmdline': 'console=fixture root=/dev/mmcblk0p6 secret=must-not-be-retained'}
        return values[path]

    def command(self, args):
        self.commands.append(args)
        return '00000000000001' if args[-1] == 'sn' else 'fixture-value'

    def paths(self, pattern):
        return []

    def sha256(self, path):
        return 'a' * 64


class BaselineTests(unittest.TestCase):
    def test_allowlist_does_not_retain_commandline_or_read_account_files(self):
        stock = StockFixture()
        report = baseline.capture(stock)
        self.assertEqual(report['errors'], [])
        self.assertEqual(report['root'], '/dev/mmcblk0p6')
        self.assertNotIn('must-not-be-retained', str(report))
        self.assertFalse(any('UDISK' in name or '/etc/' in name for name in stock.reads))
        self.assertEqual(stock.commands[0], ['/usr/bin/get_sn_mac.sh', 'sn'])
        self.assertNotIn(['/usr/bin/get_sn_mac.sh', 'mac'], stock.commands)

    def test_missing_stock_field_cannot_pass(self):
        report = baseline.capture(StockFixture())
        report['errors'].append('kernel_sha256.bootA')
        self.assertEqual(baseline.compare(report, report)['status'], 'inconclusive')

    def test_identity_or_slot_change_fails_but_boot_id_and_time_do_not(self):
        before = baseline.capture(StockFixture())
        after = dict(before, boot_id='another-boot', captured_at_utc='later')
        self.assertEqual(baseline.compare(before, after)['status'], 'passed')
        after['serial_number'] = '00000000000002'
        self.assertEqual(baseline.compare(before, after)['status'], 'failed')

    def test_missing_root_is_recorded_as_unavailable(self):
        stock = StockFixture()
        read = stock.read
        stock.read = lambda name, *args, **kwargs: 'no-root-here' if name == '/proc/cmdline' else read(name, *args, **kwargs)
        report = baseline.capture(stock)
        self.assertIn('root', report['errors'])
        self.assertIsNone(report['root'])


class StockTreeFingerprint(unittest.TestCase):
    def tree(self, value=3300000, padding=b'', duplicate=False, reverse=False):
        strings = b'compatible\0voltage\0'
        prop = lambda index, data: struct.pack('>3I',3,len(data),index)+data+bytes(-len(data)%4)
        properties = [prop(0,b'fixture,board\0'), prop(11,struct.pack('>I',value))]
        if reverse:
            properties.reverse()
        if duplicate:
            properties.append(properties[0])
        body=struct.pack('>I',1)+bytes(4)+b''.join(properties)+struct.pack('>2I',2,9)
        start=56; names=start+len(body); size=names+len(strings)+len(padding)
        return struct.pack('>10I',0xd00dfeed,size,start,names,40,17,16,0,len(strings),len(body))+bytes(16)+body+strings+padding

    def test_unused_memory_and_property_order_do_not_change_fingerprint(self):
        expected = baseline.tree_fingerprint(self.tree())
        self.assertEqual(expected, baseline.tree_fingerprint(self.tree(padding=b'arbitrary-unused-memory')))
        self.assertEqual(expected, baseline.tree_fingerprint(self.tree(reverse=True)))

    def test_electrical_property_changes_are_not_ignored(self):
        self.assertNotEqual(baseline.tree_fingerprint(self.tree()),
                            baseline.tree_fingerprint(self.tree(value=5000000)))

    def test_memory_reservations_and_boot_cpu_are_not_ignored(self):
        original = self.tree()
        h = list(struct.unpack_from('>10I', original))
        h[1] += 16; h[2] += 16; h[3] += 16
        reserved = struct.pack('>10I', *h) + struct.pack('>QQ', 0x48000000, 0x100000) + original[40:]
        expected = baseline.tree_fingerprint(original)
        self.assertNotEqual(expected, baseline.tree_fingerprint(reserved))
        changed_cpu = bytearray(original)
        struct.pack_into('>I', changed_cpu, 28, 1)
        self.assertNotEqual(expected, baseline.tree_fingerprint(changed_cpu))

    def test_duplicate_or_truncated_properties_are_rejected(self):
        for blob in (self.tree(duplicate=True), self.tree()[:-1], b'not a device tree'):
            with self.assertRaises(ValueError):
                baseline.tree_fingerprint(blob)
