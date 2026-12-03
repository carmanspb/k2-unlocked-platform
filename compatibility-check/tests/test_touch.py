# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Prevent diagnostic touch uploads and changes to the audited reset wiring."""
import struct
import unittest

from test_diagnostic import prepare


NODE = '/soc/i2c@2502c00/touchscreen@14'
GPIO = '/soc/pinctrl@2000000'
SUPPLY = '/regulator-3v3'


class TouchPolicy(unittest.TestCase):
    def properties(self):
        word = lambda value: struct.pack('>I', value)
        return {(NODE, 'compatible'): b'goodix,gt911\0', (NODE, 'reg'): word(0x14),
                (NODE, 'reset-gpios'): struct.pack('>4I', 15, 4, 14, 0),
                (NODE, 'irq-gpios'): struct.pack('>4I', 15, 4, 15, 0),
                (NODE, 'interrupt-parent'): word(15),
                (NODE, 'interrupts'): struct.pack('>3I', 4, 15, 2),
                (GPIO, 'phandle'): word(15), (GPIO, 'gpio-controller'): b'',
                (GPIO, 'compatible'): b'allwinner,sun20i-d1-pinctrl\0',
                (GPIO, 'reg'): struct.pack('>2I', 0x2000000, 0x800),
                (NODE, 'AVDD28-supply'): word(7), (NODE, 'VDDIO-supply'): word(7),
                (SUPPLY, 'phandle'): word(7), (SUPPLY, 'compatible'): b'regulator-fixed\0',
                (SUPPLY, 'regulator-min-microvolt'): word(3300000),
                (SUPPLY, 'regulator-max-microvolt'): word(3300000)}

    def test_stock_matched_wiring_and_fixed_supply_are_accepted_without_changes(self):
        properties = self.properties()
        before = properties.copy()
        prepare.check_touch_tree(properties)
        self.assertEqual(properties, before)

    def test_firmware_and_configuration_upload_properties_are_refused(self):
        for name in ('firmware-name', 'goodix,config-name'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                prepare.check_touch_tree(self.properties() | {(NODE, name): b'payload.bin\0'})

    def test_wrong_address_GPIO_IRQ_provider_and_switched_supply_are_refused(self):
        changes = [((NODE, 'compatible'), b'goodix,gt9271\0'),
                   ((NODE, 'reg'), struct.pack('>I', 0x5d)),
                   ((NODE, 'reset-gpios'), struct.pack('>4I', 15, 4, 13, 0)),
                   ((NODE, 'irq-gpios'), struct.pack('>4I', 15, 4, 15, 1)),
                   ((NODE, 'interrupt-parent'), struct.pack('>I', 99)),
                   ((NODE, 'interrupts'), struct.pack('>3I', 4, 14, 2)),
                   ((GPIO, 'compatible'), b'allwinner,other-pinctrl\0'),
                   ((GPIO, 'reg'), struct.pack('>2I', 0x7000000, 0x800)),
                   ((NODE, 'VDDIO-supply'), struct.pack('>I', 8)),
                   ((SUPPLY, 'gpio'), struct.pack('>4I', 15, 4, 1, 0)),
                   ((SUPPLY, 'regulator-max-microvolt'), struct.pack('>I', 2800000))]
        for key, value in changes:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                prepare.check_touch_tree(self.properties() | {key: value})
        properties = self.properties()
        properties.pop((NODE, 'reset-gpios'))
        with self.assertRaises(ValueError):
            prepare.check_touch_tree(properties)

    def test_other_touch_drivers_are_refused(self):
        from test_diagnostic import DiagnosticPolicy
        for name in ('TOUCHSCREEN_SUN4I', 'TOUCHSCREEN_GOODIX_BERLIN_I2C'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                prepare.check_config(DiagnosticPolicy().config() + f'CONFIG_{name}=y\n'.encode())
