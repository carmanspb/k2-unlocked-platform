# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""External-root profile guards and bounded module packaging."""
import importlib.util
from pathlib import Path
import tempfile
import struct
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / {'prepare-diagnostic': 'compatibility-check/support/prepare-diagnostic.py', 'build-kernel': 'kernel/build/build-kernel.py', 'minimal-kernel-profile': 'kernel/validate/minimal-kernel-profile.py'}[name])
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MinimalKernel(unittest.TestCase):
    def test_host_wiring_checks_do_not_relax_diagnostic_usb_or_mcu_guards(self):
        import test_diagnostic
        diagnostic = load('prepare-diagnostic')
        fixture = test_diagnostic.DeviceTreePolicy()
        args = dict(usb_status=b'disabled\0', host_status=b'okay\0', vbus_supply=True,
                    regulator_status=b'okay\0', host_wiring=True)
        tree = fixture.tree(**args)
        diagnostic.check_tree(tree, 'k2-plus', usb_host=True)
        with self.assertRaises(ValueError):
            diagnostic.check_tree(tree, 'k2-plus')
        for changes in ({'usb_status': b'okay\0'}, {'vbus_supply': False},
                        {'host_status': b'disabled\0'}, {'status': b'okay\0'}, {'host_wiring': False}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                diagnostic.check_tree(fixture.tree(**dict(args, **changes)), 'k2-plus', usb_host=True)
        changed_voltage = tree.replace(struct.pack('>I', 5000000), struct.pack('>I', 6000000))
        with self.assertRaises(ValueError):
            diagnostic.check_tree(changed_voltage, 'k2-plus', usb_host=True)

    def test_other_model_and_embedded_userspace_are_refused_before_build(self):
        build = load('build-kernel')
        for model, initramfs in (('k2-pro', None), ('k2-plus', Path('unexpected.cpio'))):
            with self.subTest(model=model), self.assertRaises(ValueError):
                build.build(SimpleNamespace(model=model, jobs=1, profile='minimal-ssh', initramfs=initramfs))

    def test_unknown_module_refuses_packaging_before_any_external_tool(self):
        policy = load('minimal-kernel-profile')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            objects = root / 'objects'
            objects.mkdir()
            for name in policy.MODULES | {'unexpected-controller.ko'}:
                (objects / name).write_bytes(b'synthetic module')
            artifacts = root / 'artifacts'
            artifacts.mkdir()
            with self.assertRaises(ValueError):
                policy.package_modules(objects, artifacts)
            self.assertEqual(list(artifacts.iterdir()), [])

    def profile(self):
        diagnostic = load('prepare-diagnostic')
        required = set(diagnostic.REQUIRED) - {'CFG80211', 'BRCMFMAC', 'INITRAMFS_COMPRESSION_NONE', 'BLK_DEV_INITRD'}
        required |= {'MODULES', 'K2_MINIMAL_LINUX', 'K2_MINIMAL_ROOT_GUARD', 'K2_WATCHDOG_FIRST', 'SQUASHFS', 'SQUASHFS_ZLIB',
                     'UNIX98_PTYS', 'DEVTMPFS', 'DEVTMPFS_MOUNT', 'CFG80211_REQUIRE_SIGNED_REGDB',
                     'CFG80211_USE_KERNEL_REGDB_KEYS', 'CRYPTO_SHA256'}
        profile = '\n'.join('CONFIG_' + name + '=y' for name in sorted(required))
        profile += '\nCONFIG_WATCHDOG_OPEN_TIMEOUT=0\nCONFIG_CFG80211=m\nCONFIG_BRCMFMAC=m\nCONFIG_BRCMUTIL=m\n'
        profile += 'CONFIG_INITRAMFS_SOURCE=""\nCONFIG_EXTRA_FIRMWARE=""\n'
        profile += 'CONFIG_LOCALVERSION="-k2-unlocked-minimal"\n'
        profile += 'CONFIG_CMDLINE="init=/usr/sbin/k2-minimal-init rootwait ro panic=0 clk_ignore_unused pd_ignore_unused regulator_ignore_unused"\n'
        return profile

    def test_external_root_policy_rejects_actuators_and_unqualified_root_paths(self):
        policy = load('minimal-kernel-profile')
        diagnostic = load('prepare-diagnostic')
        profile = self.profile()
        policy.check_config(profile, diagnostic)
        for setting in ('CONFIG_CPU_FREQ=y', 'CONFIG_REGULATOR_PWM=m', 'CONFIG_I2C_CHARDEV=y',
                        'CONFIG_BLK_DEV_INITRD=y', 'CONFIG_MODULE_UNLOAD=y', 'CONFIG_MTD=y', 'CONFIG_GPIO_CDEV=y', 'CONFIG_SPI_SPIDEV=m'):
            with self.subTest(setting=setting), self.assertRaises(ValueError):
                policy.check_config(profile + setting + '\n', diagnostic)
        for bad in ('root=/dev/mmcblk0p6', 'rw', 'rdinit=/init', 'init=/sbin/init'):
            with self.subTest(argument=bad), self.assertRaises(ValueError):
                policy.check_config(profile.replace('rootwait ro ', 'rootwait ro ' + bad + ' '), diagnostic)
        with self.assertRaises(ValueError):
            policy.check_config(profile.replace('CONFIG_K2_MINIMAL_ROOT_GUARD=y\n', ''), diagnostic)

    def test_inherited_watchdog_has_no_userspace_open_deadline(self):
        policy = load('minimal-kernel-profile')
        diagnostic = load('prepare-diagnostic')
        for profile in (self.profile().replace('CONFIG_WATCHDOG_OPEN_TIMEOUT=0', 'CONFIG_WATCHDOG_OPEN_TIMEOUT=30'),
                        self.profile().replace('CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y', 'CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=n')):
            with self.assertRaises(ValueError):
                policy.check_config(profile, diagnostic)

    def test_peripheral_opt_in_keeps_voltage_serial_and_injection_interfaces_forbidden(self):
        policy = load('minimal-kernel-profile')
        diagnostic = load('prepare-diagnostic')
        extras = ''.join('CONFIG_' + key + '=y\n' for key in sorted(policy.PERIPHERAL_REQUIRED))
        profile = self.profile() + 'CONFIG_K2_PERIPHERAL_DIAGNOSTICS=y\n' + extras
        policy.check_config(profile, diagnostic)
        with self.assertRaises(ValueError):
            policy.check_config(self.profile() + extras, diagnostic)
        for key in policy.PERIPHERAL_REQUIRED:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                policy.check_config(profile.replace('CONFIG_' + key + '=y\n', ''), diagnostic)
        for key in ('PWM', 'K2_PWM', 'CPU_FREQ', 'REGULATOR_PWM', 'INPUT_UINPUT',
                    'GPIO_CDEV', 'SPI_SPIDEV', 'USB_ACM', 'USB_SERIAL', 'MEDIA_PLATFORM_SUPPORT'):
            with self.subTest(forbidden=key), self.assertRaises(ValueError):
                policy.check_config(profile + 'CONFIG_' + key + '=y\n', diagnostic)


if __name__ == '__main__':
    unittest.main()
