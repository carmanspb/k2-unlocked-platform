# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Offline safety and boot-image format regression tests."""
import gzip
import hashlib
import importlib.util
from pathlib import Path
import stat
import struct
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('prepare', ROOT / 'compatibility-check/support/prepare-diagnostic.py')
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


class DiagnosticPolicy(unittest.TestCase):
    def config(self):
        return ('\n'.join('CONFIG_' + name + '=y' for name in prepare.REQUIRED) + '\nCONFIG_WATCHDOG_OPEN_TIMEOUT=0\nCONFIG_INITRAMFS_SOURCE="k2-diagnostic/initramfs.cpio"\nCONFIG_CMDLINE="rdinit=/init init=/k2-diagnostic-no-fallback panic=0 clk_ignore_unused pd_ignore_unused regulator_ignore_unused"\n').encode()

    def test_applet_policy_matches_userspace_builder(self):
        spec = importlib.util.spec_from_file_location('userspace', ROOT / 'compatibility-check/build/build-diagnostic-userspace.py')
        userspace = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(userspace)
        self.assertEqual(set(prepare.APPLETS), userspace.APPLETS)

    def test_busybox_requires_bounded_head_and_shell_arithmetic(self):
        spec = importlib.util.spec_from_file_location('userspace', ROOT / 'compatibility-check/build/build-diagnostic-userspace.py')
        userspace = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(userspace)
        config = (ROOT / 'compatibility-check/runtime/diagnostic/busybox.config').read_text()
        userspace.check_config(config)
        for feature in ('STATIC', 'HEAD', 'FEATURE_FANCY_HEAD', 'TIMEOUT',
                        'FEATURE_SH_MATH', 'FEATURE_SH_MATH_BASE', 'MODPROBE'):
            with self.subTest(feature=feature), self.assertRaises(ValueError):
                userspace.check_config(config.replace(f'CONFIG_{feature}=y\n', ''))

        for key in ('CONFIG_DEFAULT_MODULES_DIR="/lib/modules"',
                    'CONFIG_DEFAULT_DEPMOD_FILE="modules.dep"'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                userspace.check_config(config.replace(key, key.partition('=')[0] + '=""'))

    def test_safety_profile(self):
        prepare.check_config(self.config())
        for key in prepare.FORBIDDEN:
            for value in ('y', 'm'):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    prepare.check_config(self.config() + f'CONFIG_{key}={value}\n'.encode())

    def test_boot_watchdog_open_deadline_is_rejected(self):
        with self.assertRaises(ValueError):
            prepare.check_config(self.config().replace(b'CONFIG_WATCHDOG_OPEN_TIMEOUT=0', b'CONFIG_WATCHDOG_OPEN_TIMEOUT=30'))

    def test_PWM_requires_the_complete_restriction(self):
        keys = ('PWM', 'K2_PWM', 'K2_PWM_BACKLIGHT_ONLY')
        for missing in keys:
            candidate = self.config() + ''.join(f'CONFIG_{key}=y\n' for key in keys
                                                if key != missing).encode()
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                prepare.check_config(candidate)
        restricted = self.config() + ''.join(f'CONFIG_{key}=y\n' for key in keys).encode()
        self.assertTrue(prepare.check_config(restricted))
        for key in ('PWM_SYSFS', 'PWM_DEBUG', 'PWM_SUN4I', 'REGULATOR_PWM',
                    'BACKLIGHT_CLASS_DEVICE', 'LEDS_PWM', 'SENSORS_PWM_FAN'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                prepare.check_config(restricted + f'CONFIG_{key}=y\n'.encode())

    def test_peripheral_batch_requires_explicit_complete_profile(self):
        symbols = ('K2_PERIPHERAL_DIAGNOSTICS', 'PWM', 'K2_PWM', 'K2_PWM_BACKLIGHT_ONLY',
                   'DRM', 'DRM_SUN4I', 'DRM_SUN8I_MIXER', 'DRM_PANEL', 'K2_PANEL',
                   'INPUT_EVDEV', 'INPUT_UINPUT', 'MEDIA_SUPPORT', 'VIDEO_DEV', 'USB_VIDEO_CLASS')
        config = self.config() + ''.join('CONFIG_' + key + '=y\n' for key in symbols).encode()
        self.assertTrue(prepare.check_config(config))
        for key in symbols:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                prepare.check_config(config.replace(('CONFIG_' + key + '=y\n').encode(), b''))
        for key in ('DRM_SUN6I_DSI', 'VIDEO_CAMERA_SENSOR', 'VIDEO_CAMERA_LENS',
                    'MEDIA_PLATFORM_SUPPORT', 'BACKLIGHT_PWM', 'REGULATOR_PWM', 'CPU_FREQ'):
            with self.subTest(unsafe=key), self.assertRaises(ValueError):
                prepare.check_config(config + ('CONFIG_' + key + '=y\n').encode())

    def test_init_fallback_guard_is_required(self):
        with self.assertRaises(ValueError):
            prepare.check_config(self.config().replace(b' init=/k2-diagnostic-no-fallback', b''))

    def test_required_features(self):
        for key in prepare.REQUIRED:
            with self.subTest(key=key), self.assertRaises(ValueError):
                prepare.check_config(self.config().replace(f'CONFIG_{key}=y\n'.encode(), b''))

    def test_diagnostics_refuse_untracked_EXTRA_FIRMWARE(self):
        with self.assertRaises(ValueError):
            prepare.check_config(self.config() + b'CONFIG_EXTRA_FIRMWARE="brcm/test.bin"\n')

    def test_embedded_configuration(self):
        config = self.config()
        inner = b'prefixIKCFG_ST' + gzip.compress(config, mtime=0) + b'IKCFG_EDtail'
        image = b'ARM-zImage-prefix' + gzip.compress(inner, mtime=0) + b'padding'
        self.assertEqual(prepare.embedded_config(image), config)
        with self.assertRaises(ValueError):
            prepare.embedded_config(b'no embedded configuration')

    def test_arm_static_elf(self):
        elf = bytearray(84)
        elf[:7] = b'\x7fELF\x01\x01\x01'
        struct.pack_into('<H', elf, 18, 40)
        struct.pack_into('<I', elf, 28, 52)
        struct.pack_into('<HH', elf, 42, 32, 1)
        struct.pack_into('<I', elf, 52, 1)
        prepare.check_static_arm(elf)
        prepare.check_slot_logger(elf)
        with self.assertRaises(ValueError):
            prepare.check_slot_logger(elf + b'slotlog-test-payload-flushed')
        struct.pack_into('<I', elf, 52, 3)
        with self.assertRaises(ValueError):
            prepare.check_static_arm(elf)
        with self.assertRaises(ValueError):
            prepare.check_static_arm(b'not an executable')

    def test_input_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / 'zImage').write_bytes(b'tampered')
            with self.assertRaises(ValueError):
                prepare.checked_file(path, {'files': {'zImage': '0' * 64}}, 'zImage')

    def test_other_RTC_drivers_are_rejected(self):
        for name in ('RTC_DRV_SUNXI', 'RTC_DRV_PL031', 'RTC_DRV_AC100'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                prepare.check_config(self.config() + f'CONFIG_{name}=y\n'.encode())


class ArchiveFormat(unittest.TestCase):
    def unpack(self, data):
        entries = {}
        offset = 0
        while True:
            self.assertEqual(data[offset:offset + 6], b'070701')
            fields = [int(data[offset + 6 + i * 8:offset + 14 + i * 8], 16) for i in range(13)]
            offset += 110
            name = data[offset:offset + fields[11] - 1].decode()
            offset = (offset + fields[11] + 3) & ~3
            payload = data[offset:offset + fields[6]]
            offset = (offset + fields[6] + 3) & ~3
            if name == 'TRAILER!!!':
                return entries
            self.assertNotIn(name, entries)
            entries[name] = (fields, payload)

    def test_ramdisk_is_deterministic_and_contains_only_expected_files(self):
        first, compressed = prepare.ramdisk(b'synthetic-busybox', b'synthetic-logger')
        self.assertEqual(prepare.ramdisk(b'synthetic-busybox', b'synthetic-logger'), (first, compressed))
        self.assertEqual(gzip.decompress(compressed), first)
        entries = self.unpack(first)
        expected = {'bin', 'dev', 'proc', 'sys', 'run', 'persist', 'bin/k2-persist', 'dev/console', 'bin/busybox', 'init', 'dhcp', 'usb', 'watchdog-status', 'emergency-restart'}
        expected |= {'bin/' + name for name in prepare.APPLETS}
        self.assertEqual(set(entries), expected)
        for fields, _ in entries.values():
            self.assertEqual(fields[2:4], [0, 0])
            self.assertEqual(fields[5], 0)
        console = entries['dev/console'][0]
        self.assertTrue(stat.S_ISCHR(console[1]))
        self.assertEqual(console[9:11], [5, 1])
        self.assertEqual(entries['bin/sh'][1], b'busybox')
        self.assertTrue(stat.S_ISLNK(entries['bin/sh'][0][1]))

    def test_bootloader_padding_preserves_tree_and_reserves_fixup_space(self):
        tree = DeviceTreePolicy().tree()
        padded = prepare.pad_bootloader_tree(tree)
        self.assertEqual(len(padded), len(tree) + 8192)
        self.assertEqual(struct.unpack_from('>I', padded, 4)[0], len(padded))
        self.assertEqual(padded[:4], tree[:4])
        self.assertEqual(padded[8:len(tree)], tree[8:])
        self.assertEqual(padded[len(tree):], bytes(8192))
        prepare.check_tree(padded, 'k2-plus')
        for invalid in (b'short', tree + b'wrong-size'):
            with self.assertRaises(ValueError):
                prepare.pad_bootloader_tree(invalid)

    def test_optional_slot_logger_is_a_regular_root_owned_executable(self):
        archive, _ = prepare.ramdisk(b'bb', b'logger', b'slot-logger')
        entries = self.unpack(archive)
        fields, data = entries['bin/k2-slotlog']
        self.assertEqual(data, b'slot-logger')
        self.assertEqual(fields[1], stat.S_IFREG | 0o755)
        self.assertEqual(fields[2:4], [0, 0])

    def test_appended_tree_matches_arm_zimage_boundary(self):
        kernel = bytearray(128)
        struct.pack_into('<III', kernel, 36, 0x016f2818, 0, len(kernel))
        tree = b'diagnostic-tree'
        self.assertEqual(prepare.append_linux_tree(bytes(kernel), tree), bytes(kernel) + tree)
        for bad in (bytes(kernel) + b'padding', b'short', b'k' * 128):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                prepare.append_linux_tree(bad, tree)

    def test_android_v2_layout_and_payload_digest(self):
        kernel = b'kernel' * 400
        dtb = b'\xd0\x0d\xfe\xed' + b'tree' * 17
        image = prepare.boot_image(kernel, dtb, 'k2-plus')
        self.assertEqual(len(image), 16 * 1024 * 1024)
        self.assertEqual(image[:8], b'ANDROID!')
        fields = struct.unpack_from('<10I', image, 8)
        self.assertEqual(fields, (len(kernel), 0x40008000, 0, 0x41000000,
                                 0, 0x40f00000, 0x40000100, 2048, 2, 0))
        self.assertEqual(image[2048:2048 + len(kernel)], kernel)
        digest = hashlib.sha1()
        self.assertEqual(struct.unpack_from('<IQIIQ', image, 1632), (0, 0, 1660, len(dtb), 0x42800000))
        offset = 2048 + (len(kernel) + 2047) // 2048 * 2048
        self.assertEqual(image[offset:offset + len(dtb)], dtb)
        for payload in (kernel, b'', b'', b'', dtb):
            digest.update(payload)
            digest.update(struct.pack('<I', len(payload)))
        self.assertEqual(image[576:596], digest.digest())
        self.assertIn(b'rdinit=/init', image[64:576])

    def test_oversized_and_missing_payloads_rejected(self):
        for kernel in (b'', b'k' * (16 * 1024 * 1024)):
            with self.assertRaises(ValueError):
                prepare.boot_image(kernel, b'\xd0\x0d\xfe\xed' + b'k' * 40, 'k2-plus')

class DeviceTreePolicy(unittest.TestCase):
    def tree_string_table(self):
        strings = b'compatible\0status\0dr_mode\0usb0_vbus-supply\0'
        argument_index = len(strings)
        strings += b'bootargs\0'
        reg_index = len(strings); strings += b'reg\0'
        clocks_index = len(strings); strings += b'clock-names\0'
        irq_index = len(strings); strings += b'interrupts\0'
        phandle_index = len(strings); strings += b'phandle\0'
        gpio_index = len(strings); strings += b'gpio\0'
        minimum_index = len(strings); strings += b'regulator-min-microvolt\0'
        maximum_index = len(strings); strings += b'regulator-max-microvolt\0'
        return (strings, argument_index, reg_index, clocks_index, irq_index, phandle_index,
                gpio_index, minimum_index, maximum_index)

    def finish_tree(self, structure, strings):
        start = 56
        header = struct.pack('>10I', 0xd00dfeed, start + len(structure) + len(strings),
                             start, start + len(structure), 40, 17, 16, 0,
                             len(strings), len(structure))
        return header + b'\0' * 16 + structure + strings

    @staticmethod
    def beeper_node(node, prop, word, status):
        if status is None:
            return b''
        return node(b'beeper') + prop(0, b'pwm-beeper\0') + prop(11, status) + word(2)

    def tree(self, model=b'creality,k2plus\0', status=b'disabled\0',
             usb_mode=b'peripheral\0', usb_status=b'okay\0',
             host_status=b'disabled\0', vbus_supply=False,
             regulator_status=b'disabled\0', chosen=True, bootargs=None, host_wiring=False,
             beeper_status=None):
        def word(value):
            return struct.pack('>I', value)
        def node(name):
            value = name + b'\0'
            return word(1) + value + b'\0' * (-len(value) % 4)
        def prop(index, value):
            return word(3) + word(len(value)) + word(index) + value + b'\0' * (-len(value) % 4)
        (strings, argument_index, reg_index, clocks_index, irq_index, phandle_index,
         gpio_index, minimum_index, maximum_index) = self.tree_string_table()
        structure = node(b'') + prop(0, model)
        structure += self.beeper_node(node, prop, word, beeper_status)
        if chosen:
            structure += node(b'chosen')
            if bootargs is not None:
                structure += prop(argument_index, bootargs)
            structure += word(2)
        structure += node(b'soc') + node(b'watchdog@20500a0')
        structure += prop(0, b'allwinner,sun20i-d1-wdt-reset\0allwinner,sun20i-d1-wdt\0')
        structure += prop(11, b'okay\0') + prop(reg_index, struct.pack('>2I', 0x020500a0, 0x20))
        structure += prop(clocks_index, b'hosc\0losc\0') + prop(irq_index, struct.pack('>3I', 0, 63, 4)) + word(2)
        structure += node(b'watchdog@1700400') + prop(11, b'reserved\0') + word(2)
        structure += node(b'serial@2500400')
        structure += prop(0, b'snps,dw-apb-uart\0') + prop(11, status)
        structure += word(2) + node(b'usb@4100000') + prop(11, usb_status) + prop(18, usb_mode)
        structure += word(2)
        for name in (b'usb@4101000', b'usb@4101400'):
            structure += node(name)
            if host_status is not None:
                structure += prop(11, host_status)
            structure += word(2)
        structure += node(b'phy@4100400')
        if vbus_supply:
            structure += prop(26, word(0x17))
        structure += word(2)
        if host_wiring:
            structure += node(b'pinctrl@2000000') + prop(phandle_index, word(0xf)) + word(2)
        structure += word(2)
        structure += node(b'regulator-usb0-vbus') + prop(11, regulator_status)
        if host_wiring:
            structure += prop(phandle_index, word(0x17))
            structure += prop(gpio_index, struct.pack('>4I', 0xf, 5, 3, 0))
            structure += prop(minimum_index, word(5000000)) + prop(maximum_index, word(5000000))
        structure += word(2)
        structure += word(2) + word(9)
        return self.finish_tree(structure, strings)

    def test_beeper_stays_disabled_inside_diagnostic(self):
        prepare.check_tree(self.tree(beeper_status=b'disabled\0'), 'k2-plus')
        with self.assertRaisesRegex(ValueError, 'Beeper must stay disabled'):
            prepare.check_tree(self.tree(beeper_status=b'okay\0'), 'k2-plus')

    def test_appended_snapshot_flag_preserves_hardware_and_reservations(self):
        for args in (None, b'console=ttyS0 rdinit=/init\0'):
            original = self.tree(bootargs=args)
            changed = prepare.appended_slot_log_tree(original)
            prepare.check_tree(changed, 'k2-plus')
            self.assertEqual(changed[40:56], original[40:56])
            self.assertIn(b'k2_slot_log=1\0', changed)
            if args:
                self.assertIn(args[:-1] + b' k2_slot_log=1\0', changed)
            self.assertEqual(prepare.appended_slot_log_tree(changed), changed)
            header = struct.unpack_from('>10I', changed)
            self.assertEqual(header[1], len(changed))
            self.assertEqual(header[3], header[2] + header[9])
            self.assertEqual(header[3] + header[8], len(changed))

    def test_appended_snapshot_flag_rejects_invalid_reservation_map(self):
        for offset in (0, 41, 56, 0xffffffff):
            data = bytearray(self.tree())
            struct.pack_into('>I', data, 16, offset)
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                prepare.appended_slot_log_tree(bytes(data))

    def test_appended_snapshot_flag_requires_valid_chosen(self):
        for data in (b'short', self.tree(chosen=False),
                     self.tree(bootargs=b'k2_slot_log=0\0'),
                     self.tree(bootargs=b'k2_slot_log=1 k2_slot_log=1\0'),
                     self.tree(bootargs=b'unterminated')):
            with self.subTest(data=data[-30:]), self.assertRaises(ValueError):
                prepare.appended_slot_log_tree(data)

    def test_matching_model_and_disabled_mcu(self):
        prepare.check_tree(self.tree(), 'k2-plus')

    def test_wrong_model_rejected(self):
        with self.assertRaises(ValueError):
            prepare.check_tree(self.tree(), 'k2-pro')

    def test_enabled_printer_uart_rejected(self):
        with self.assertRaises(ValueError):
            prepare.check_tree(self.tree(status=b'okay\0'), 'k2-plus')

    def test_disabled_diagnostic_usb_rejected(self):
        with self.assertRaises(ValueError):
            prepare.check_tree(self.tree(usb_status=b'disabled\0'), 'k2-plus')

    def test_diagnostic_usb_host_mode_rejected(self):
        with self.assertRaises(ValueError):
            prepare.check_tree(self.tree(usb_mode=b'host\0'), 'k2-plus')

    def test_competing_usb0_host_controllers_rejected(self):
        for status in (b'okay\0', None):
            with self.subTest(status=status), self.assertRaises(ValueError):
                prepare.check_tree(self.tree(host_status=status), 'k2-plus')

    def test_usb0_host_vbus_supply_rejected(self):
        with self.assertRaises(ValueError):
            prepare.check_tree(self.tree(vbus_supply=True), 'k2-plus')

    def test_usb0_vbus_source_rejected(self):
        with self.assertRaises(ValueError):
            prepare.check_tree(self.tree(regulator_status=b'okay\0'), 'k2-plus')

    def test_invalid_tree_bounds_rejected(self):
        with self.assertRaises(ValueError):
            prepare.check_tree(self.tree()[:-1], 'k2-plus')




class BacklightPWMPolicy(unittest.TestCase):
    def properties(self):
        cell = lambda *values: struct.pack('>' + 'I' * len(values), *values)
        pwm, pins = '/soc/pwm@2000c00', '/soc/pinctrl@2000000/pwm5-pf6-pin'
        ccu, fixed, supply = '/soc/clock-controller@2001000', '/dcxo-clk', '/regulator-1v8'
        return {
            (pwm, 'compatible'): b'allwinner,sun20i-d1-pwm\0', (pwm, 'status'): b'okay\0',
            (pwm, 'reg'): cell(0x2000c00, 0x400), (pwm, '#pwm-cells'): cell(3),
            (pwm, 'clock-names'): b'mod\0bus\0', (pwm, 'clocks'): cell(5, 4, 45),
            (pwm, 'resets'): cell(4, 13), (pwm, 'pinctrl-names'): b'default\0',
            (pwm, 'pinctrl-0'): cell(51), (pins, 'phandle'): cell(51),
            (pins, 'pins'): b'PF6\0', (pins, 'function'): b'pwm5\0',
            (fixed, 'phandle'): cell(5), (fixed, 'compatible'): b'fixed-clock\0',
            (fixed, '#clock-cells'): cell(0), (fixed, 'clock-frequency'): cell(24000000),
            (ccu, 'phandle'): cell(4), (ccu, 'compatible'): b'allwinner,sun20i-d1-ccu\0',
            (ccu, 'reg'): cell(0x2001000, 0x1000),
            ('/soc/pinctrl@2000000', 'compatible'): b'allwinner,sun20i-d1-pinctrl\0',
            ('/soc/pinctrl@2000000', 'reg'): cell(0x2000000, 0x800),
            ('/soc/pinctrl@2000000', 'vcc-pf-supply'): cell(8),
            (supply, 'phandle'): cell(8), (supply, 'compatible'): b'regulator-fixed\0',
            (supply, 'regulator-min-microvolt'): cell(1800000),
            (supply, 'regulator-max-microvolt'): cell(1800000),
            ('/backlight', 'status'): b'disabled\0',
            ('/regulator-vdd-cpu', 'status'): b'disabled\0',
        }

    def test_verified_controller_only_wiring(self):
        prepare.check_backlight_pwm_tree(self.properties(), 'k2-plus')
        with self.assertRaises(ValueError):
            prepare.check_backlight_pwm_tree(self.properties(), 'k2-pro')

    def test_miswiring_and_live_consumers_are_refused(self):
        cell = lambda *values: struct.pack('>' + 'I' * len(values), *values)
        mutations = [
            ('/backlight', 'status', b'okay\0'),
            ('/regulator-vdd-cpu', 'status', b'okay\0'),
            ('/soc/pwm@2000c00', 'clocks', cell(5, 4, 44)),
            ('/soc/pwm@2000c00', 'resets', cell(4, 12)),
            ('/soc/pwm@2000c00', 'assigned-clock-rates', cell(12000000)),
            ('/soc/pwm@2000c00', 'pinctrl-0', cell(51, 52)),
            ('/soc/pinctrl@2000000/pwm5-pf6-pin', 'pins', b'PD22\0'),
            ('/soc/pinctrl@2000000/pwm5-pf6-pin', 'function', b'pwm7\0'),
            ('/soc/pinctrl@2000000/pwm5-pf6-pin', 'output-high', b''),
            ('/regulator-1v8', 'gpio', cell(19, 3, 22, 0)),
            ('/regulator-1v8', 'regulator-min-microvolt', cell(3300000)),
            ('/dcxo-clk', 'clock-frequency', cell(12000000)),
            ('/extra-consumer', 'pwms', cell(58, 7, 5000, 0)),
            ('/duplicate-provider', 'phandle', cell(51)),
        ]
        for path, name, value in mutations:
            properties = self.properties(); properties[path, name] = value
            with self.subTest(path=path, name=name), self.assertRaises(ValueError):
                prepare.check_backlight_pwm_tree(properties, 'k2-plus')


if __name__ == '__main__':
    unittest.main()
