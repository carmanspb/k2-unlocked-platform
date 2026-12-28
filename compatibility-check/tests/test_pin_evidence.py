# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Test the exact shared read-only collector with stock and trial DT property layouts."""
import pathlib
import struct
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class PinEvidence(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.dt = self.root / 'dt'
        self.debug = self.root / 'debug'
        self.binary = self.root / 'collector'
        self.dt.mkdir()
        self.debug.mkdir()
        subprocess.run(['cc', '-DK2_PIN_TEST', '-Wall', '-Wextra', '-Werror', '-o',
                        str(self.binary), str(ROOT / 'runtime/shared-trial/pin-evidence.c')], check=True)
        self.prop('soc/pinctrl@2000000/phandle', 19)
        self.prop('soc/pinctrl@2000000/#gpio-cells', 3)
        self.prop('soc/pinctrl@2000000/dsi-pins/phandle', 21)
        self.prop('soc/pinctrl@2000000/dsi-pins/pins', b'PD0\0PD1\0')
        self.prop('soc/pinctrl@2000000/dsi-pins/function', b'dsi\0')
        self.prop('private/serial-number', b'PRIVATE-DONT-REPORT\0')

    def prop(self, path, *values):
        target = self.dt / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(values[0] if isinstance(values[0], bytes) else struct.pack('>'+'I'*len(values), *values))

    def capture(self):
        return subprocess.check_output([str(self.binary), str(self.dt), str(self.debug)], text=True)

    def test_stock_proprietary_and_trial_standard_gpio(self):
        self.prop('soc/lcd0@5461000/lcd_gpio_0', 19, 4, 13, 0)
        self.prop('soc/lcd0@5461000/lcd_bl_en', 19, 5, 0, 0)
        self.prop('soc/lcd0@5461000/lcd_dclk_freq', 25)
        self.prop('soc/lcd0@5461000/lcd_hv_sync_polarity', 0)
        self.prop('soc/dsi@5450000/panel@0/panel-timing/clock-frequency', 25000000)
        self.prop('soc/dsi@5450000/panel@0/panel-timing/hsync-active', 1)
        self.prop('soc/twi@2502c00/ctp@14/ctp_int_port', 19, 4, 15, 0)
        self.prop('soc/twi@2502c00/ctp@14/ctp_wakeup', 19, 4, 14, 0)
        self.prop('soc/dsi@5450000/pinctrl-0', 21)
        self.prop('soc/dsi@5450000/panel@0/reset-gpios', 19, 4, 13, 0)
        self.prop('soc/dsi@5450000/panel@0/nv-reset-gpios', 19, 3, 19, 0)
        self.prop('soc/dsi@5450000/interrupts', 0, 15, 4)
        self.prop('soc/mmc@4021000/reset-gpios', 19, 6, 15, 1)
        pinmux = self.debug / 'pinctrl' / '2000000.pinctrl' / 'pinmux-pins'
        pinmux.parent.mkdir(parents=True)
        pinmux.write_text('pin 141 (PE13): panel (GPIO UNCLAIMED)\npin 1 (PA1): PRIVATE-DONT-REPORT\n')
        drm = self.debug / 'dri' / '0' / 'state'
        drm.parent.mkdir(parents=True)
        drm.write_text('   mode: "480x800": 58 25000 480 490 500 510 800 804 824 844 0x48 0x0\n'
                       '   private: PRIVATE-DONT-REPORT\n')
        actual = self.capture()
        for marker in ('lcd_gpio_0=PE13', 'lcd_bl_en=PF0', 'ctp_int_port=PE15', 'ctp_wakeup=PE14',
                       'reset-gpios=PE13', 'nv-reset-gpios=PD19', 'pinctrl-0=PD0,PD1 function=dsi', 'dt-irq', 'reset-gpios=PG15 flags=0x1',
                       'live-pin pin 141 (PE13): panel', 'live-pinctrl=available',
                       'lcd_dclk_freq=25', 'lcd_hv_sync_polarity=0', 'clock-frequency=25000000',
                       'hsync-active=1', 'drm-mode: "480x800"'):
            self.assertIn(marker, actual)
        self.assertNotIn('PRIVATE-DONT-REPORT', actual)
        self.assertLessEqual(len(actual), 6144)

    def test_unknown_phandle_and_missing_live_state(self):
        self.prop('panel/reset-gpios', 99, 4, 13, 0)
        actual = self.capture()
        self.assertIn('dt-pin-unresolved /panel reset-gpios', actual)
        self.assertIn('live-pinctrl=unavailable', actual)
        self.assertNotIn('reset-gpios=PE13', actual)
