# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise compiled framebuffer bounds and device-open restrictions without hardware."""
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which('cc'), 'native compiler required')
class PeripheralBounds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        root = Path(cls.temp.name)
        source = root / 'harness.c'
        source.write_text('#define main diagnostic_program_main\n#include "' +
                          str(ROOT / 'compatibility-check/runtime/diagnostic/peripherals.c') + '"\n#undef main\n' + '''
int bounds(unsigned x, unsigned y, unsigned stride, unsigned size, unsigned offset, unsigned bits) {
 struct fb_var_screeninfo v={.xres=x,.yres=y,.yoffset=offset,.bits_per_pixel=bits,
 .red={.length=8,.offset=16},.green={.length=8,.offset=8},.blue={.length=8,.offset=0}};
 struct fb_fix_screeninfo f={.line_length=stride,.smem_len=size};
 return framebuffer_layout(&v,&f);
}
int open_path(const char *path) { return device(path,O_RDONLY); }
const char *test_beeper_driver(const char *model) { return beeper_driver(model); }
int test_beeper_identity(const char *driver,const char *name) { return beeper_identity(driver,name); }
int test_beeper_pulse_fd(int fd) { return beeper_pulse_fd(fd); }
int cursor_control(const char *path) { return stop_cursor_blink(path); }
int draw_lock(const char *path) { return screen_lock_at(path,0); }
const char *stage_label(const char *stage) { return ui_stage_text(stage); }
int save_valid_test_frame(const char *path, const char *data, size_t size, int bad, int *saved) {
 return save_valid_frame_at(path,0,data,size,bad?V4L2_BUF_FLAG_ERROR:0,saved);
}
int save_test_frame(const char *path, unsigned video, const char *data, size_t size) {
 return save_frame_at(path,video,data,size);
}
''')
        library = root / 'test.so'
        subprocess.run(['cc', '-shared', '-fPIC', '-O2', '-Wall', '-Wextra', '-Werror',
                        str(source), '-o', str(library)], check=True)
        cls.library = ctypes.CDLL(str(library))
        cls.library.bounds.argtypes = [ctypes.c_uint] * 6
        cls.library.open_path.argtypes = [ctypes.c_char_p]
        cls.library.test_beeper_driver.argtypes = [ctypes.c_char_p]
        cls.library.test_beeper_driver.restype = ctypes.c_char_p
        cls.library.test_beeper_identity.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        cls.library.test_beeper_pulse_fd.argtypes = [ctypes.c_int]
        cls.library.cursor_control.argtypes = [ctypes.c_char_p]
        cls.library.draw_lock.argtypes = [ctypes.c_char_p]
        cls.library.stage_label.argtypes = [ctypes.c_char_p]
        cls.library.stage_label.restype = ctypes.c_char_p
        cls.library.save_valid_test_frame.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
        cls.library.save_test_frame.argtypes = [ctypes.c_char_p, ctypes.c_uint, ctypes.c_char_p, ctypes.c_size_t]

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_beeper_uses_only_known_platform_driver_and_name(self):
        for model, driver in ((b'k2-plus', b'pwm-beeper'), (b'k2-pro', b'gpio-beeper'),
                              (b'k2', b'gpio-beeper'), (b'unknown', None)):
            self.assertEqual(self.library.test_beeper_driver(model), driver)
        for driver, name, accepted in ((b'pwm-beeper', b'pwm-beeper', 1),
                                       (b'gpio-beeper', b'beeper', 1),
                                       (b'gpio-beeper', b'gpio-beeper', 1),
                                       (b'gpio-beeper', b'pwm-beeper', 0),
                                       (b'hid-generic', b'beeper', 0),
                                       (b'pwm-beeper', b'Goodix', 0)):
            self.assertEqual(self.library.test_beeper_identity(driver, name), accepted)

    def test_buzzer_pulse_is_bounded_and_switches_off(self):
        import struct
        import time
        reader, writer = os.pipe()
        try:
            start = time.monotonic()
            self.assertEqual(self.library.test_beeper_pulse_fd(writer), 0)
            self.assertGreaterEqual(time.monotonic() - start, 0.05)
            self.assertLess(time.monotonic() - start, 1)
            events = struct.Struct('@llHHi')
            data = os.read(reader, events.size * 2)
            self.assertEqual([row[2:] for row in events.iter_unpack(data)], [(0x12, 1, 1), (0x12, 1, 0)])
        finally:
            os.close(reader)
            os.close(writer)
        self.assertEqual(self.library.test_beeper_pulse_fd(-1), -1)

    def test_qualified_single_and_double_buffer_layouts(self):
        self.assertEqual(self.library.bounds(480, 800, 1920, 1536000, 0, 32), 1)
        self.assertEqual(self.library.bounds(480, 800, 1920, 3072000, 800, 32), 1)

    def test_unqualified_modes_and_out_of_bounds_mapping_are_refused(self):
        cases = [(800,480,3200,1536000,0,32), (480,800,1919,1536000,0,32),
                 (480,800,1920,1535999,0,32), (480,800,1920,1536000,800,32),
                 (480,800,1920,2**32-1,0,32), (480,800,1920,1536000,2**32-1,32),
                 (480,800,1920,1536000,0,16)]
        for case in cases:
            with self.subTest(case=case):
                self.assertEqual(self.library.bounds(*case), 0)

    def test_unrelated_character_devices_are_never_opened(self):
        for path in (b'/dev/null', b'/dev/ttyS0', b'/dev/ttyUSB0', b'/dev/mmcblk0p4'):
            with self.subTest(path=path):
                self.assertEqual(self.library.open_path(path), -1)

    def test_cursor_control_disables_blinking_and_rejects_links_or_missing_control(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            control = folder / 'cursor_blink'
            control.write_text('1\n')
            self.assertEqual(self.library.cursor_control(str(control).encode()), 0)
            self.assertEqual(control.read_text(), '0\n')
            control.write_text('1\n')
            alias = folder / 'alias'
            alias.symlink_to(control)
            self.assertEqual(self.library.cursor_control(str(alias).encode()), -1)
            self.assertEqual(control.read_text(), '1\n')
            self.assertEqual(self.library.cursor_control(str(folder / 'missing').encode()), -1)
            self.assertEqual(self.library.cursor_control(str(folder).encode()), -1)

    def test_loading_updates_cannot_draw_while_target_sequence_holds_lock(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = str(Path(temporary) / 'screen.lock').encode()
            first = self.library.draw_lock(path)
            self.assertGreaterEqual(first, 0)
            try:
                self.assertEqual(self.library.draw_lock(path), -1)
            finally:
                os.close(first)
            second = self.library.draw_lock(path)
            self.assertGreaterEqual(second, 0)
            os.close(second)

    def test_loading_labels_describe_fixed_stages_without_elapsed_time(self):
        labels = {b'wifi': b'Checking Wi-Fi', b'camera': b'Checking camera',
                  b'ready': b'Starting checks automatically',
                  b'checking': b'Checking printer hardware', b'internet': b'Checking internet access',
                  b'display': b'Preparing screen and touch checks',
                  b'saving': b'Saving results', b'returning': b'Returning to original firmware'}
        for stage, label in labels.items():
            self.assertEqual(self.library.stage_label(stage), label)
        self.assertEqual(self.library.stage_label(b'arbitrary text'), b'Kernel compatibility test')

    def test_first_valid_camera_frame_is_saved_after_initial_errors(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            saved = ctypes.c_int(0)
            capture = lambda data, bad=0: self.library.save_valid_test_frame(
                str(folder).encode(), data, len(data), bad, ctypes.byref(saved))
            for _ in range(2):
                self.assertEqual(capture(b'bad', 1), 0)
                self.assertEqual(saved.value, 0)
                self.assertFalse((folder / 'camera-video0.frame').exists())
            self.assertEqual(capture(b'first-valid'), 1)
            self.assertEqual(saved.value, 1)
            self.assertEqual(capture(b'later-valid'), 0)
            self.assertEqual((folder / 'camera-video0.frame').read_bytes(), b'first-valid')

    def test_failed_frame_save_does_not_consume_the_valid_frame_opportunity(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / 'private'
            saved = ctypes.c_int(0)
            capture = lambda: self.library.save_valid_test_frame(
                str(folder).encode(), b'valid', 5, 0, ctypes.byref(saved))
            self.assertEqual(capture(), -1)
            self.assertEqual(saved.value, 0)
            folder.mkdir(mode=0o700)
            self.assertEqual(capture(), 1)
            self.assertEqual((folder / 'camera-video0.frame').read_bytes(), b'valid')

    def test_frame_evidence_is_private_bounded_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            save = lambda directory, number=0, size=3: self.library.save_test_frame(
                str(directory).encode(), number, b'abc', size)
            self.assertEqual(save(folder), 0)
            frame = folder / 'camera-video0.frame'
            self.assertEqual(frame.read_bytes(), b'abc')
            self.assertEqual(frame.stat().st_mode & 0o777, 0o600)
            self.assertEqual(save(folder), -1)
            victim = folder / 'unrelated'; victim.write_bytes(b'preserved')
            (folder / 'camera-video1.frame').symlink_to(victim)
            self.assertEqual(save(folder, 1), -1)
            self.assertEqual(victim.read_bytes(), b'preserved')
            self.assertEqual(save(folder, 16), -1)
            self.assertEqual(save(folder, 2, 0), -1)
            self.assertEqual(save(folder, 2, 8*1024*1024+1), -1)
            alias = folder / 'alias'; alias.symlink_to(folder)
            self.assertEqual(save(alias, 2), -1)
            folder.chmod(0o755)
            self.assertEqual(save(folder, 2), -1)


class PeripheralTree(unittest.TestCase):
    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('peripheral_prepare', ROOT / 'compatibility-check/support/prepare-diagnostic.py')
        self.prepare = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.prepare)

    def properties(self):
        import struct
        cell = lambda *values: struct.pack('>' + 'I' * len(values), *values)
        p = {('/panel', 'compatible'): b'creality,k2plus-panel\0',
             ('/panel', 'creality,stock-gc9503-rgb'): b'', ('/panel', 'power-supply'): cell(7),
             ('/regulator-3v3', 'phandle'): cell(7), ('/regulator-3v3', 'compatible'): b'regulator-fixed\0',
             ('/regulator-3v3', 'regulator-min-microvolt'): cell(3300000),
             ('/regulator-3v3', 'regulator-max-microvolt'): cell(3300000),
             ('/soc/pinctrl@2000000', 'phandle'): cell(15),
             ('/soc/pinctrl@2000000/lcd-rgb666-k2-pins', 'function'): b'lcd0\0',
             ('/soc/pinctrl@2000000/lcd-rgb666-k2-pins', 'pins'):
                 b''.join(('PD'+str(n)).encode()+b'\0' for n in range(22))}
        for name, bank, pin in [('reset-gpios',4,13),('spi-scl-gpios',1,11),
                                ('spi-sda-gpios',1,10),('spi-cs-gpios',1,12),('aux-gpios',1,9)]:
            p['/panel',name] = cell(15,bank,pin,0)
        return p

    def test_runtime_gc9503_wiring_and_preserved_electrical_settings(self):
        self.prepare.check_peripheral_tree(self.properties(), 'k2-plus')
        with self.assertRaises(ValueError):
            self.prepare.check_peripheral_tree(self.properties(), 'k2-pro')

    def test_miswired_or_unqualified_electrical_profile_is_refused(self):
        import struct
        mutations = [('/panel','aux-gpios',struct.pack('>4I',15,3,22,0)),
                     ('/panel','backlight',struct.pack('>I',64)),
                     ('/panel','creality,stock-gc9503-rgb',b'wrong'),
                     ('/regulator-3v3','regulator-max-microvolt',struct.pack('>I',5000000)),
                     ('/regulator-3v3','gpio',struct.pack('>I',1)),
                     ('/soc/pinctrl@2000000/lcd-rgb666-k2-pins','drive-strength',struct.pack('>I',30)),
                     ('/soc/pinctrl@2000000/lcd-rgb666-k2-pins','pins',b'PD22\0')]
        for path, name, value in mutations:
            with self.subTest(property=name), self.assertRaises(ValueError):
                p = self.properties(); p[path,name] = value
                self.prepare.check_peripheral_tree(p, 'k2-plus')
