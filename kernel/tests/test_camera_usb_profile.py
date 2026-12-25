"""Verify interval accounting and reject misleading USB measurements."""
import copy
import gzip
from pathlib import Path
import runpy
import tempfile
import unittest


PROFILE = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                            'validate/camera-usb-profile.py'))


class CameraUSBProfileTests(unittest.TestCase):
    def test_tick_based_cpu_accounting_has_an_explicit_warning(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'proc').mkdir()
            with gzip.open(root / 'proc/config.gz', 'wt') as stream:
                stream.write('# CONFIG_IRQ_TIME_ACCOUNTING is not set\n')
            result = PROFILE['cpu_accounting'](root)
            self.assertFalse(result['irq_time_accounting'])
            self.assertFalse(result['virtual_cpu_accounting'])
            self.assertIn('undercount', result['note'])

    def test_missing_kernel_config_is_unknown_instead_of_assumed_accurate(self):
        with tempfile.TemporaryDirectory() as directory:
            result = PROFILE['cpu_accounting'](Path(directory))
            self.assertIsNone(result['irq_time_accounting'])
            self.assertIn('unavailable', result['note'])

    def samples(self):
        before = {'time': 1, 'cpu': {'cpu0': [0] * 8}, 'irq': [10, 0],
                  'tasklets': [10, 0], 'urbs': 100,
                  'uvc': dict(frames=0, packets=0, empty=0, errors=0, invalid=0)}
        after = copy.deepcopy(before)
        after.update(time=3, cpu={'cpu0': [10, 0, 10, 40, 10, 0, 30, 0]},
                     irq=[26, 0], tasklets=[24, 0], urbs=180,
                     uvc=dict(frames=30, packets=80, empty=79, errors=0, invalid=0))
        return before, after

    def test_rates_and_iowait_are_accounted_separately(self):
        result = PROFILE['summarize'](*self.samples())
        self.assertEqual(result['frames_per_second'], 15)
        self.assertEqual(result['header_only_percent'], 98.75)
        self.assertEqual(result['urb_submissions_per_second'], 40)
        self.assertEqual(result['irq_per_second_by_cpu'], [8, 0])
        self.assertEqual(result['cpu']['cpu0'], {'busy_percent': 50, 'softirq_percent': 30})

    def test_reset_counters_fail_instead_of_reporting_improvement(self):
        before, after = self.samples()
        after['urbs'] = 0
        with self.assertRaisesRegex(ValueError, 'reset'):
            PROFILE['summarize'](before, after)

    def test_cpu_topology_change_is_rejected(self):
        before, after = self.samples()
        after['cpu']['cpu1'] = [0] * 8
        with self.assertRaisesRegex(ValueError, 'topology'):
            PROFILE['summarize'](before, after)

    def test_guest_ticks_are_not_counted_twice(self):
        counters = PROFILE['cpu_counters']('cpu0 1 2 3 4 5 6 7 8 9 10\n')
        self.assertEqual(counters, {'cpu0': list(range(1, 9))})

    def test_vector_parser_ignores_irq_description(self):
        self.assertEqual(PROFILE['vector_counters']('242: 123 456 GIC ehci_hcd:usb3', '242'),
                         [123, 456])

    def test_incomplete_uvc_statistics_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            PROFILE['uvc_counters']('frames: 12\npackets: 90\n')

    def camera(self, root, name, host='4101000.usb', port='1', driver='uvcvideo'):
        device = root / 'sys/bus/usb/devices' / name
        target = root / 'sys/devices/platform' / host / name
        target.mkdir(parents=True)
        device.parent.mkdir(parents=True, exist_ok=True)
        device.symlink_to(target)
        interface = target / (name + ':1.0')
        interface.mkdir()
        (interface / 'driver').symlink_to(root / 'sys/bus/usb/drivers' / driver)
        for key, value in dict(idVendor='a108', idProduct='2240', busnum=name.split('-')[0],
                               devnum='2', devpath=port, speed='480').items():
            (device / key).write_text(value)
        return device

    def test_statistics_follow_bus_and_device_numbers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            device = self.camera(root, '3-1')
            self.camera(root, '1-1.2', '4200000.usb', '1.2')
            self.camera(root, '2-1', '4200000.usb')
            stats = root / 'sys/kernel/debug/usb/uvcvideo/3-2-1/stats'
            stats.parent.mkdir(parents=True)
            stats.touch()
            self.assertEqual(PROFILE['camera_paths'](root), (device, stats, 'ehci_hcd:usb3'))
            (device / 'devnum').write_text('4')
            with self.assertRaisesRegex(ValueError, 'statistics'):
                PROFILE['camera_paths'](root)

    def test_ambiguous_camera_selection_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.camera(root, '3-1')
            self.camera(root, '4-1')
            with self.assertRaisesRegex(ValueError, 'exactly one'):
                PROFILE['camera_paths'](root)

    def test_no_automatic_fallback_to_hub_or_unrelated_interface(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.camera(root, '3-1.2', port='1.2')
            self.camera(root, '4-1', driver='cdc_acm')
            with self.assertRaisesRegex(ValueError, 'exactly one'):
                PROFILE['camera_paths'](root)
