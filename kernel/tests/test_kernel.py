# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Offline regression checks for board arithmetic and recovered panel commands."""
import ctypes
import hashlib
import importlib.util
from pathlib import Path
import random
import re
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]


def setUpModule():
    # Synthetic version identity for offline tests; not a release bootstrap value.
    versions = mock.patch.dict('os.environ', K2_KERNEL_VERSION='1.0.0')
    versions.start()
    unittest.addModuleCleanup(versions.stop)


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'kernel/build' / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Command(ctypes.Structure):
    _fields_ = [('count', ctypes.c_ubyte), ('delay', ctypes.c_ushort),
                ('bytes', ctypes.c_ubyte * 65)]


class BoardData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        directory = Path(cls.temp.name)
        harness = directory / 'harness.c'
        harness.write_text('''
#include "board-math.h"
#include "panel-data.h"
#include <string.h>
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#include "k2-st7701.h"
#include "k2-nv3049.h"
const struct k2_panel_command *nv_commands(void) {
    return k2_nv3049_commands;
}
unsigned int nv_count(void) {
    return ARRAY_SIZE(k2_nv3049_commands);
}
const struct k2_spi_profile *spi_profile(const char *name) {
    return k2_find_spi_panel(name);
}
int cell(const unsigned char *data, unsigned int size, uint32_t *word) {
    return k2_cell_word(data, size, word);
}
unsigned int profile(unsigned int speed, unsigned int bin) {
    return k2_speed_profile(speed, bin);
}
int ticks(uint64_t rate, uint64_t ns, uint64_t duty, uint32_t *out) {
    return k2_pwm_ticks(rate, ns, duty, out, out + 1, out + 2);
}
const struct k2_panel_command *commands(int pro) {
    return pro ? k2_pro_commands : k2_plus_commands;
}
unsigned int command_count(int pro) {
    return pro ? sizeof(k2_pro_commands) / sizeof(*k2_pro_commands)
               : sizeof(k2_plus_commands) / sizeof(*k2_plus_commands);
}
''')
        library = directory / 'harness.so'
        subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', '-shared', '-fPIC',
                        '-I', str(ROOT / 'kernel/drivers'), str(harness), '-o', str(library)], check=True)
        cls.library = ctypes.CDLL(str(library))
        cls.library.ticks.argtypes = [ctypes.c_uint64] * 3 + [ctypes.POINTER(ctypes.c_uint32)]
        cls.library.profile.argtypes = [ctypes.c_uint32] * 2

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def ticks(self, rate, period, duty):
        values = (ctypes.c_uint32 * 3)()
        status = self.library.ticks(rate, period, duty, values)
        return status, list(values)

    def test_shared_image_appends_its_normal_init_entry(self):
        build = load_script('build-kernel')
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            obj, artifacts = base / 'build', base / 'artifacts'
            (obj / 'arch/arm/boot').mkdir(parents=True)
            artifacts.mkdir()
            (obj / '.config').write_text('fixture')
            (obj / 'arch/arm/boot/zImage').write_bytes(b'kernel')
            dtb = base / 'tree.dtb'
            dtb.write_bytes(b'tree')
            pack = mock.Mock(return_value=b'image')
            packer = dict(append_linux_tree=lambda *_: b'combined',
                          pad_bootloader_tree=lambda data: data, android_boot_image=pack)
            options = SimpleNamespace(shared=True, profile='fixture', minimal=False)
            with mock.patch.object(build.runpy, 'run_path', return_value=packer):
                build.package_kernel(options, obj, artifacts, dtb, 'fixture', None)
            self.assertEqual(pack.call_args.args[-1], 'console=ttyS0,115200 rootwait init=/sbin/init')
            self.assertEqual((artifacts / 'fixture.img').read_bytes(), b'image')

    def test_ehci_default_patch_preserves_override_and_is_repeatable(self):
        support = load_script('apply-kernel-support')
        original = (" */\n#define\tEHCI_TUNE_FLS\t\t1\t/* (medium) 512-frame schedule */\n\n"
                    "/* Initial IRQ latency:  faster than hw default */\n"
                    "static int log2_irq_thresh;\t\t// 0 to 6\n"
                    "module_param (log2_irq_thresh, int, S_IRUGO);\n"
                    'MODULE_PARM_DESC (log2_irq_thresh, "log2 IRQ latency, 1-64 microframes");\n\n')
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            target = source / 'drivers/usb/host/ehci-hcd.c'
            target.parent.mkdir(parents=True)
            target.write_text(original)
            support.apply_ehci_threshold_patch(source)
            patched = target.read_text()
            support.apply_ehci_threshold_patch(source)
            self.assertEqual(target.read_text(), patched)
            self.assertIn('static int log2_irq_thresh = 3;', patched)
            self.assertIn('module_param (log2_irq_thresh, int, S_IRUGO);', patched)
            target.write_text(original.replace('static int log2_irq_thresh;',
                                               'static int log2_irq_thresh = 2;'))
            with self.assertRaisesRegex(ValueError, 'Unexpected EHCI source'):
                support.apply_ehci_threshold_patch(source)

    def test_cedrus_sram_patch_is_repeatable_and_rejects_unknown_source(self):
        support = load_script('apply-kernel-support')
        driver = ('\t}\n\n\tret = sunxi_sram_claim(dev->dev);\n'
                  '\tif (ret) {\n\t\tdev_err(dev->dev, "Failed to claim SRAM\\n");\n'
                  '\n\t\tgoto err_mem;\n')
        binding = ('  - clocks\n  - clock-names\n  - resets\n  - allwinner,sram\n'
                   '\nallOf:\n  - if:\n')
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            target = source / 'drivers/staging/media/sunxi/cedrus/cedrus_hw.c'
            schema = source / ('Documentation/devicetree/bindings/media/'
                               'allwinner,sun4i-a10-video-engine.yaml')
            target.parent.mkdir(parents=True)
            schema.parent.mkdir(parents=True)
            target.write_text(driver)
            schema.write_text(binding)
            support.apply_cedrus_sram_patch(source)
            patched = target.read_text(), schema.read_text()
            self.assertIn('if (ret && ret != -ENOENT)', patched[0])
            self.assertNotIn('  - allwinner,sram', patched[1])
            support.apply_cedrus_sram_patch(source)
            self.assertEqual((target.read_text(), schema.read_text()), patched)
            target.write_text(driver.replace('if (ret)', 'if (ret < 0)'))
            schema.write_text(binding)
            with self.assertRaisesRegex(ValueError, 'Unexpected Cedrus source'):
                support.apply_cedrus_sram_patch(source)

    def test_speed_cell_reads_first_word_of_full_chipid(self):
        value = ctypes.c_uint32()
        data = (ctypes.c_ubyte * 17)(0, 0x60, 0, 0, *([0xab] * 13))
        self.assertEqual(self.library.cell(data, 16, ctypes.byref(value)), 0)
        self.assertEqual(value.value, 0x6000)
        self.assertEqual(self.library.cell(data, 4, ctypes.byref(value)), 0)
        for size in (0, 17):
            self.assertNotEqual(self.library.cell(data, size, ctypes.byref(value)), 0)

    def test_cpu_bins(self):
        for bin_value in range(65536):
            self.assertEqual(self.library.profile(0x6000, bin_value), 0)
            self.assertEqual(self.library.profile(0, bin_value), 2 if bin_value & 0xe000 else 1)

    def test_real_pwm_consumers(self):
        self.assertEqual(self.ticks(24000000, 5000, 2500), (0, [0, 120, 60]))
        self.assertEqual(self.ticks(24000000, 100000, 100000), (0, [0, 2400, 2400]))

    def test_pwm_invalid_and_overflow(self):
        for values in [(0, 5000, 0), (24000000, 0, 0), (24000000, 1, 0),
                       (24000000, 5000, 5001), (2**64 - 1, 2**64 - 1, 0),
                       (24000000, 699040001, 0)]:
            self.assertNotEqual(self.ticks(*values)[0], 0)

    def test_pwm_rounding_and_range(self):
        rng = random.Random(2026)
        for _ in range(3000):
            rate = rng.choice([24000000, 12000000, 3000000])
            ns = rng.randint(100, 600000000)
            duty_ns = rng.randint(0, ns)
            status, (prescale, period, duty) = self.ticks(rate, ns, duty_ns)
            self.assertEqual(status, 0)
            self.assertLessEqual(prescale, 255)
            self.assertTrue(1 <= period <= 65535)
            self.assertTrue(0 <= duty <= period)
            # Realized period/duty never exceed the request; floor error is < one tick.
            scale = prescale + 1
            for ticks, request in [(period, ns), (duty, duty_ns)]:
                error = request * rate - ticks * scale * 1000000000
                self.assertTrue(0 <= error < scale * 1000000000)

    def test_nv3049_panel_transactions(self):
        self.library.nv_commands.restype = ctypes.POINTER(Command)
        self.assertEqual(self.library.nv_count(), 160)
        self.check_trace(self.library.nv_commands()[:160],
                         '27e1d030099a3de56e24b566ba2dc41f6c882ba185a4646972c64c8db3b4e2bc')

    def test_stock_spi_panel_transactions(self):
        class Profile(ctypes.Structure):
            _fields_ = [('id', ctypes.c_char_p), ('commands', ctypes.POINTER(Command)),
                        ('count', ctypes.c_uint), ('half_period_us', ctypes.c_uint),
                        ('settle_ms', ctypes.c_uint)]

        lookup = self.library.spi_profile
        lookup.argtypes = [ctypes.c_char_p]
        lookup.restype = ctypes.POINTER(Profile)
        for name in (b'gc9503cv_ue_480_800', b'st7701_9bit_mipi_tjc_480_800',
                     b'st7701_9bit_spi_dc_480_800x', b''):
            self.assertFalse(lookup(name))
        # Independent ARM traces of the stock F008 writes and millisecond delays.
        for variant, period, settle, expected in [
            ('tjc', 2, 50, '8d7383a74898aee9c2aff260f72c5514cf58d0b599d41389aee9fa1634265269'),
            ('tjc_lc', 2, 0, 'bbca68d40e9a963b41abca0814b6f752a7adce55f951817501d6c57b61f54fe8'),
            ('tjc_lc6', 10, 0, '4c236ee057fd5f8b5c732f4574b54bbdf5da937adffaa264d9f57820718af71d'),
            ('dc', 2, 0, 'ec5b6b9824ee92b3a6f13883560283f5af316e3e08c93e05165b18ec3900cd59'),
        ]:
            with self.subTest(variant=variant):
                profile = lookup(f'st7701_9bit_spi_{variant}_480_800'.encode()).contents
                self.assertEqual((profile.half_period_us, profile.settle_ms), (period, settle))
                self.check_trace(profile.commands[:profile.count], expected)

    def check_trace(self, rows, expected):
        trace = b''
        for row in rows:
            self.assertLessEqual(row.count, 65)
            trace += bytes([row.count]) + row.delay.to_bytes(2, 'little') + bytes(row.bytes[:row.count])
        self.assertEqual(hashlib.sha256(trace).hexdigest(), expected)

    def test_reference_panel_transactions(self):
        self.library.commands.restype = ctypes.POINTER(Command)
        # Plus: public release trace. TJC: stock 1.1.8.3 executed command table, including delays.
        for pro, count, expected in [
            (0, 39, 'af2498d142ae81ab915d1eef84e822fdcee6a693726ad41cc72c5b286d5852ae'),
            (1, 50, '8bcb67879d80329a0cc229dae1806617b3eb770a7cfc8b970d0d301339a24f3f'),
        ]:
            self.assertEqual(self.library.command_count(pro), count)
            commands = self.library.commands(pro)
            self.check_trace(commands[:count], expected)


class SourceIntegration(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.source = Path(self.temp.name)
        (self.source / 'drivers/cpufreq').mkdir(parents=True)
        (self.source / 'Makefile').write_text('VERSION = 6\nPATCHLEVEL = 18\nSUBLEVEL = 66\n')
        for name in ['Kconfig', 'Makefile']:
            (self.source / 'drivers' / name).write_text('# upstream\n')
        self.cpufreq = self.source / 'drivers/cpufreq/cpufreq-dt-platdev.c'
        self.cpufreq.write_text('static const struct of_device_id blocklist[] __initconst = {\n};\n')
        machine = self.source / 'arch/arm/mach-sunxi/sunxi.c'
        machine.parent.mkdir(parents=True)
        machine.write_text('static const char * const sun8i_board_dt_compat[] = {\n};\n')
        # Reconstruct the pinned upstream contexts for the real patch utility.
        patch = ''.join(p.read_text() for p in sorted((ROOT / 'kernel/patches/6.18.66').glob('*.patch')))
        current, lines, collecting = None, [], False
        for row in patch.splitlines(keepends=True):
            if row.startswith('--- a/'):
                if current:
                    target = self.source / current
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(''.join(lines))
                current, collecting = row[6:].strip(), False
                previous = self.source / current
                lines = previous.read_text().splitlines(keepends=True) if previous.exists() else []
            elif row.startswith('diff --git ') or row == '---\n':
                collecting = False
            elif row.startswith('@@ '):
                start = int(re.match(r'@@ -(\d+)', row).group(1))
                lines.extend('\n' for _ in range(start - 1 - len(lines)))
                collecting = True
            elif collecting and row == '\n':
                lines.append(row)
            elif collecting and row[:1] in (' ', '-'):
                lines.append(row[1:])
        if current:
            target = self.source / current
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(''.join(lines))
        self.support = load_script('apply-kernel-support')

    def tearDown(self):
        self.temp.cleanup()

    def test_idempotent_hooks_and_profile_ordering(self):
        self.support.apply(self.source)
        snapshot = {str(p.relative_to(self.source)): p.read_bytes()
                    for p in self.source.rglob('*') if p.is_file()}
        self.support.apply(self.source)
        self.assertEqual(snapshot, {str(p.relative_to(self.source)): p.read_bytes()
                                   for p in self.source.rglob('*') if p.is_file()})
        self.assertEqual(self.cpufreq.read_text().count('creality,k2plus'), 1)
        self.assertEqual(self.cpufreq.read_text().count('creality,k2pro'), 1)
        self.assertEqual(self.cpufreq.read_text().count('creality,k2"'), 1)
        self.assertIn('#if IS_ENABLED(CONFIG_K2_BOARD_SUPPORT)', self.cpufreq.read_text())
        machine = (self.source / 'arch/arm/mach-sunxi/sunxi.c').read_text()
        self.assertEqual(machine.count('creality,k2plus'), 1)
        self.assertEqual(machine.count('creality,k2pro'), 1)
        self.assertEqual(machine.count('creality,k2"'), 1)

    def test_dsi_waits_for_tcon_top_at_bind_on_d1_only(self):
        self.support.apply(self.source)
        driver = self.source / 'drivers/gpu/drm/sun4i/sun6i_mipi_dsi.c'
        bind, probe = driver.read_text().split('drm_encoder_helper_add', 1)
        match = 'of_device_is_compatible(dev->of_node, "allwinner,sun20i-d1-mipi-dsi")'
        self.assertIn('if (' + match + ')', bind)
        self.assertIn('return dev_err_probe', bind)
        self.assertIn('!' + match, probe)
        for block in (bind, probe):
            self.assertEqual(block.count('devm_clk_get(dev, "mod")'), 1)

    def test_changed_emac_context_preserves_all_sources(self):
        path = self.source / 'drivers/net/ethernet/stmicro/stmmac/dwmac-sun8i.c'
        path.write_text('unexpected upstream driver')
        before = {str(p.relative_to(self.source)): p.read_bytes()
                  for p in self.source.rglob('*') if p.is_file()}
        with self.assertRaises(ValueError):
            self.support.apply(self.source)
        after = {str(p.relative_to(self.source)): p.read_bytes()
                 for p in self.source.rglob('*') if p.is_file()}
        self.assertEqual(before, after)

    def test_wifi_country_policy_is_opt_in_and_patch_is_idempotent(self):
        self.support.apply_wifi_country_hint_patch(self.source)
        folder = self.source / 'drivers/net/wireless/broadcom/brcm80211/brcmfmac'
        common = (folder / 'common.c').read_text()
        self.assertIn('static bool brcmf_ignore_country_ie;', common)
        self.assertIn('module_param_named(ignore_country_ie, brcmf_ignore_country_ie, bool, 0444)', common)
        self.assertIn('settings->ignore_country_ie = brcmf_ignore_country_ie;', common)
        cfg = (folder / 'cfg80211.c').read_text()
        self.assertIn('if (cfg->pub->settings->ignore_country_ie)\n\t\twiphy->regulatory_flags |= REGULATORY_COUNTRY_IE_IGNORE;', cfg)
        before = {p.name: p.read_bytes() for p in folder.iterdir()}
        self.support.apply_wifi_country_hint_patch(self.source)
        self.assertEqual(before, {p.name: p.read_bytes() for p in folder.iterdir()})

    def test_changed_wifi_context_refuses_all_patch_writes(self):
        folder = self.source / 'drivers/net/wireless/broadcom/brcm80211/brcmfmac'
        (folder / 'common.h').write_text('changed upstream layout\n')
        before = {p.name: p.read_bytes() for p in folder.iterdir()}
        with self.assertRaisesRegex(ValueError, 'Unexpected brcmfmac source'):
            self.support.apply_wifi_country_hint_patch(self.source)
        self.assertEqual(before, {p.name: p.read_bytes() for p in folder.iterdir()})

    def test_partial_emac_patch_is_refused_without_writes(self):
        self.support.apply(self.source)
        binding = self.source / 'Documentation/devicetree/bindings/net/allwinner,sun8i-a83t-emac.yaml'
        binding.write_text('partially changed binding')
        before = {str(p.relative_to(self.source)): p.read_bytes()
                  for p in self.source.rglob('*') if p.is_file()}
        with self.assertRaises(ValueError):
            self.support.apply(self.source)
        after = {str(p.relative_to(self.source)): p.read_bytes()
                 for p in self.source.rglob('*') if p.is_file()}
        self.assertEqual(before, after)

    def test_foreign_directory_preserved(self):
        directory = self.source / 'drivers/k2'
        directory.mkdir()
        (directory / 'precious').write_text('keep')
        with self.assertRaises(ValueError):
            self.support.apply(self.source)
        self.assertEqual((directory / 'precious').read_text(), 'keep')

    def test_cpu_hook_blocks_unbinned_fallback_with_bin_driver_disabled(self):
        self.support.apply(self.source)
        text = self.cpufreq.read_text().replace('CONFIG_K2_BOARD_SUPPORT', 'CONFIG_K2_CPUFREQ')
        self.cpufreq.write_text(text)
        self.support.apply(self.source)
        text = self.cpufreq.read_text()
        self.assertNotIn('CONFIG_K2_CPUFREQ', text)
        self.assertEqual(text.count('creality,k2plus'), 1)
        self.assertIn('CONFIG_K2_BOARD_SUPPORT', text)

    def test_wrong_upstream_anchor_does_not_modify(self):
        self.cpufreq.write_text('unexpected upstream content')
        with self.assertRaises(ValueError):
            self.support.apply(self.source)
        self.assertFalse((self.source / 'drivers/k2').exists())

    def test_wrong_version_rejected(self):
        for patchlevel, sublevel in ((19, 0), (18, 37), (18, 65)):
            (self.source / 'Makefile').write_text(f'VERSION = 6\nPATCHLEVEL = {patchlevel}\nSUBLEVEL = {sublevel}\n')
            with self.subTest(patchlevel=patchlevel, sublevel=sublevel), self.assertRaises(ValueError):
                self.support.apply(self.source)

    def test_machine_match_is_required_before_modification(self):
        (self.source / 'arch/arm/mach-sunxi/sunxi.c').write_text('changed upstream')
        with self.assertRaises(ValueError):
            self.support.apply(self.source)
        self.assertFalse((self.source / 'drivers/k2').exists())

    def test_backlight_controller_refuses_other_profiles_before_build(self):
        build = load_script('build-kernel')
        for model, profile in [('k2-pro', 'diagnostic'), ('k2-plus', 'standard')]:
            with self.subTest(model=model, profile=profile), self.assertRaises(ValueError):
                build.build(SimpleNamespace(model=model, jobs=1, profile=profile,
                                            backlight_pwm_controller=True))

    def test_stock_wait_probe_refuses_other_profiles_before_build(self):
        build = load_script('build-kernel')
        for model, profile, peripheral in [('k2-pro','diagnostic',True),('k2-plus','standard',True),('k2-plus','diagnostic',False)]:
            with self.subTest(model=model,profile=profile,peripheral=peripheral),self.assertRaises(ValueError):
                build.build(SimpleNamespace(model=model,jobs=1,profile=profile,
                                            peripheral_drivers=peripheral,stock_watchdog_wait_probe=True))

    def test_watchdog_first_refuses_other_profiles_and_combined_experiments(self):
        build = load_script('build-kernel')
        for model,profile,peripheral,wait in [('k2-pro','diagnostic',True,False),('k2-plus','standard',True,False),('k2-plus','diagnostic',False,False),('k2-plus','diagnostic',True,True)]:
            with self.subTest(model=model,profile=profile,peripheral=peripheral,wait=wait),self.assertRaises(ValueError):
                build.build(SimpleNamespace(model=model,jobs=1,profile=profile,peripheral_drivers=peripheral,
                                            stock_watchdog_wait_probe=wait,watchdog_first_restart_probe=True))

    def test_qualified_profiles_preserve_restart_and_pwm_selection(self):
        build = load_script('build-kernel')
        cases = [
            ({'shared': True}, (True, False, False)),
            ({'profile': 'minimal-ssh'}, (False, True, False)),
            ({'profile': 'diagnostic', 'peripheral_drivers': True}, (False, False, True)),
            ({'profile': 'diagnostic', 'peripheral_drivers': True,
              'watchdog_first_restart_probe': True}, (False, True, True)),
            ({'developer_slot': 'A'}, (False, True, False)),
            ({'developer_slot_b': True}, (False, True, False)),
        ]
        for values, expected in cases:
            with self.subTest(values=values):
                profile = build.select_profile(SimpleNamespace(model='k2-plus', jobs=1, **values))
                self.assertEqual((profile.model_restart, profile.watchdog_first, profile.pwm_controller), expected)

    def test_kernel_build_does_not_publish_after_failed_validation(self):
        build = load_script('build-kernel')
        args = SimpleNamespace(model='k2-plus', jobs=1)
        with mock.patch.object(build, 'prepare_sources', return_value=(None, None, None, self.source)), \
                mock.patch.object(build, 'configure_base', return_value=(None, None)), \
                mock.patch.object(build, 'configure_initramfs', return_value=(None, False)), \
                mock.patch.object(build, 'kernel_make', return_value=(None, None)), \
                mock.patch.object(build, 'validate_configuration', side_effect=ValueError('invalid config')), \
                mock.patch.object(build, 'compile_kernel') as compile_kernel, \
                mock.patch.object(build, 'artifact_directory') as artifact_directory:
            (self.source / '.config').write_text('synthetic configuration')
            with self.assertRaisesRegex(ValueError, 'invalid config'):
                build.build(args)
            compile_kernel.assert_not_called()
            artifact_directory.assert_not_called()

    def test_c_only_toolchain_rejects_ambient_probes_and_missing_target_headers(self):
        build = load_script('build-kernel')
        good = 'CONFIG_RUSTC_VERSION=0\nCONFIG_RUSTC_LLVM_VERSION=0\nCONFIG_CC_CAN_LINK=y\n'
        build.validate_c_toolchain(good)
        for invalid, message in (
                (good + 'CONFIG_RUST=y\n', 'Rust is not supported'),
                (good.replace('CONFIG_RUSTC_VERSION=0', 'CONFIG_RUSTC_VERSION=109500'), 'ambient Rust'),
                (good.replace('CONFIG_RUSTC_LLVM_VERSION=0', 'CONFIG_RUSTC_LLVM_VERSION=220102'), 'ambient Rust'),
                (good + 'CONFIG_RUSTC_HAS_SPAN_FILE=y\n', 'ambient Rust'),
                (good.replace('CONFIG_CC_CAN_LINK=y\n', ''), 'target C library')):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, message):
                build.validate_c_toolchain(invalid)

    def test_kbuild_excludes_rust_from_config_and_compile(self):
        build = load_script('build-kernel')
        config = self.source / '.config'
        config.write_text('CONFIG_RUSTC_VERSION=0\nCONFIG_RUSTC_LLVM_VERSION=0\nCONFIG_CC_CAN_LINK=y\n')
        args = SimpleNamespace(cross_compile='arm-linux-gnueabihf-')
        with mock.patch.object(build.subprocess, 'run') as run:
            make, env = build.kernel_make(args, self.source, self.source)
            self.assertIn('RUSTC=/bin/false', make)
            run.assert_called_once_with(make + ['olddefconfig'], env=env, check=True)
        config.write_text('CONFIG_RUST=y\n')
        with mock.patch.object(build.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'Rust is not supported'):
                build.kernel_make(args, self.source, self.source)
            run.assert_not_called()

    def test_toolchain_receipt_binds_config_and_real_tool_versions(self):
        build = load_script('build-kernel')
        config = 'CONFIG_RUSTC_VERSION=0\nCONFIG_RUSTC_LLVM_VERSION=0\nCONFIG_CC_CAN_LINK=y\n'
        args = SimpleNamespace(cross_compile='arm-linux-gnueabihf-')
        with mock.patch.object(build.subprocess, 'check_output',
                               side_effect=['gcc 15.2\n', 'as 2.46\n', 'ld 2.46\n', 'gzip 1.14\n']):
            receipt = build.toolchain_receipt(args, config)
        self.assertEqual(receipt, {'gcc': 'gcc 15.2', 'assembler': 'as 2.46',
                                   'linker': 'ld 2.46', 'gzip': 'gzip 1.14', 'rust': 'disabled',
                                   'cc_can_link': True, 'config_sha256': hashlib.sha256(config.encode()).hexdigest()})

    def test_standard_kernel_refuses_missing_runtime_prerequisites(self):
        build = load_script('build-kernel')
        args = SimpleNamespace(model='k2-plus', jobs=1, shared=True)
        options = build.select_profile(args)
        identity = build.select_identity(args, options)
        config = (ROOT / 'kernel/configs/k2_defconfig').read_text()
        self.assertIn('# CONFIG_FRAMEBUFFER_CONSOLE is not set', config)
        config += ('CONFIG_KEXEC_CORE=y\nCONFIG_EXTRA_FIRMWARE=""\n'
                   'CONFIG_K2_MODEL_RESTART=y\n')
        self.assertIsNone(build.validate_configuration(config, options, identity, None, None))
        for symbol in ('KEXEC', 'KEXEC_CORE', 'IRQ_TIME_ACCOUNTING', 'HOTPLUG_CPU', 'AUTO_ZRELADDR', 'SYN_COOKIES', 'IPV6', 'SWAP',
                       'ZRAM_BACKEND_LZ4', 'ZRAM_DEF_COMP_LZ4', 'VIDEO_SUNXI'):
            with self.subTest(symbol=symbol), self.assertRaisesRegex(ValueError, symbol):
                build.validate_configuration(config.replace(f'CONFIG_{symbol}=y\n', ''),
                                             options, identity, None, None)

    def test_standard_kernel_requires_optional_swap_backends_as_modules(self):
        build = load_script('build-kernel')
        args = SimpleNamespace(model='k2-plus', jobs=1, shared=True)
        options = build.select_profile(args)
        identity = build.select_identity(args, options)
        config = (ROOT / 'kernel/configs/k2_defconfig').read_text()
        config += ('CONFIG_KEXEC_CORE=y\nCONFIG_EXTRA_FIRMWARE=""\n'
                   'CONFIG_K2_MODEL_RESTART=y\n')
        self.assertIsNone(build.validate_configuration(config, options, identity, None, None))
        for symbol in ('ZRAM', 'ZSMALLOC', 'LZ4_COMPRESS', 'VIDEO_SUNXI_CEDRUS'):
            for value in ('y', 'n'):
                with self.subTest(symbol=symbol, value=value):
                    changed = config.replace(f'CONFIG_{symbol}=m',
                                             f'CONFIG_{symbol}={value}')
                    with self.assertRaisesRegex(ValueError, symbol):
                        build.validate_configuration(changed, options, identity,
                                                     None, None)

    def test_diagnostic_initramfs_preserves_privacy_and_source_identity(self):
        build = load_script('build-kernel')
        output = self.source / 'output'
        output.mkdir()
        obj = output / 'build'
        obj.mkdir()
        (obj / '.config').write_text('')
        archive = output / 'diagnostic.cpio'
        archive.write_bytes(b'070701synthetic')
        args = SimpleNamespace(model='k2-plus', jobs=1, profile='diagnostic', initramfs=archive)
        options = build.select_profile(args)
        identity = build.select_identity(args, options)
        with mock.patch.object(build, 'protect_private_initramfs', return_value=True) as protect:
            digest, private = build.configure_initramfs(args, options, identity, self.source, obj, output)
        protect.assert_called_once_with(output, archive.read_bytes())
        self.assertTrue(private)
        self.assertEqual(digest, hashlib.sha256(archive.read_bytes()).hexdigest())
        self.assertEqual((self.source / 'k2-diagnostic/initramfs.cpio').read_bytes(), archive.read_bytes())
        self.assertIn('CONFIG_INITRAMFS_SOURCE="k2-diagnostic/initramfs.cpio"', (obj / '.config').read_text())

    def test_unknown_model_rejected_without_build(self):
        build = load_script('build-kernel')
        with self.assertRaises(ValueError):
            build.build(SimpleNamespace(model='k2'))

    def test_shared_artifacts_replaces_only_the_requested_release(self):
        build = load_script('build-kernel')
        parent = self.source / 'kernel/artifacts'
        target = parent / '6.18.66-k2unlocked-0.1.0'
        target.mkdir(parents=True)
        (target / 'stale.img').touch()
        sibling = parent / '6.18.66-k2unlocked-0.2.0'
        sibling.mkdir()
        with mock.patch.object(build, 'ROOT', self.source):
            self.assertEqual(build.recreate_shared_artifacts(target.name), target)
            alias = parent / 'alias'
            alias.symlink_to(sibling, target_is_directory=True)
            with self.assertRaises(ValueError):
                build.recreate_shared_artifacts(alias.name)
        self.assertEqual(list(target.iterdir()), [])
        self.assertTrue(sibling.is_dir())

    def test_existing_unrelated_output_preserved(self):
        build = load_script('build-kernel')
        output = self.source / 'output'
        output.mkdir()
        precious = output / 'precious'
        precious.write_text('keep')
        with mock.patch.object(build, 'sha256', return_value=build.ARCHIVE_SHA256):
            for reuse in (False, True):
                with self.assertRaises(ValueError):
                    build.prepare(self.source / 'archive', output, reuse)
        self.assertEqual(precious.read_text(), 'keep')
        self.assertEqual(list(output.iterdir()), [precious])

    def test_source_cache_validates_support_and_patch_inputs(self):
        build = load_script('build-kernel')
        support = self.source / 'kernel/build/apply-kernel-support.py'
        patches = self.source / 'kernel/patches' / build.VERSION
        support.parent.mkdir(parents=True)
        patches.mkdir(parents=True)
        support.write_text('apply original patch')
        patch = patches / '0023-ethernet-mac.patch'
        patch.write_text('original patch')
        archive = self.source / 'source.tar.xz'
        with tarfile.open(archive, 'w:xz') as compressed:
            entry = tarfile.TarInfo(f'linux-{build.VERSION}')
            entry.type = tarfile.DIRTYPE
            compressed.addfile(entry)
        output = self.source / 'output'
        archive_digest = build.sha256(archive)
        with mock.patch.object(build, 'ROOT', self.source), mock.patch.object(build, 'ARCHIVE_SHA256', archive_digest):
            source = build.prepare(archive, output, False)
            marker = output / build.MARKER
            original = marker.read_text()
            self.assertEqual(build.prepare(archive, output, True), source)
            patch.unlink()
            with self.assertRaisesRegex(ValueError, 'fresh output directory'):
                build.prepare(archive, output, True)
            patch.write_text('different patch')
            with self.assertRaisesRegex(ValueError, 'fresh output directory'):
                build.prepare(archive, output, True)
            patch.write_text('original patch')
            self.assertEqual(build.prepare(archive, output, True), source)
            support.write_text('different registration')
            with self.assertRaisesRegex(ValueError, 'fresh output directory'):
                build.prepare(archive, output, True)
            self.assertEqual(marker.read_text(), original)
            marker.write_text(archive_digest + '\n')
            with self.assertRaisesRegex(ValueError, 'fresh output directory'):
                build.prepare(archive, output, True)
            self.assertEqual(marker.read_text(), archive_digest + '\n')
            self.assertTrue(source.is_dir())

    def test_build_rejects_unverified_archive(self):
        build = load_script('build-kernel')
        archive = self.source / 'source.tar.xz'
        archive.write_bytes(b'not the pinned source')
        output = self.source / 'output'
        with self.assertRaises(ValueError):
            build.prepare(archive, output, False)
        self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
