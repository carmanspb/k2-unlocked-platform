# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Validate the paired boot selectors before applying a redundant transaction."""

from contextlib import nullcontext
import os
import json
from pathlib import Path
import runpy
import re
import shlex
import subprocess
import sys
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
backend = runpy.run_path(str(ROOT / "platform/update/boot-selection"))


class StockCommands:
    """Model stock U-Boot's semicolon parser and fail-fast multi-variable run."""

    def __init__(self, values, failure=''):
        self.values = values
        self.failure = failure
        self.events = []

    def execute(self, command):
        result = 0
        for part in command.split(';'):
            expanded = re.sub(r'\$\{([^}]+)\}', lambda m: self.values.get(m[1], ''), part)
            words = shlex.split(expanded)
            if words:
                result |= self.dispatch(words)
        return result

    def dispatch(self, words):
        if words[0] == 'setenv':
            if words[1] == self.failure or (self.failure == 'marker' and
                    words[1] == 'bootargs' and any(w.startswith('k2_dev_origin=') for w in words[2:])):
                return 1
            self.values[words[1]] = ' '.join(words[2:])
        elif words[0] == 'run':
            for name in words[1:]:
                if name not in self.values or self.execute(self.values[name]):
                    return 1
        elif words[0] == 'sunxi_flash':
            self.events.append(f'LOADED {words[3]} {self.values["root_partition"]}')
        elif words[0] == 'bootm':
            self.events.append('STARTUP ' + self.values['bootargs'] + ' init=/sbin/init')
        else:
            return 1
        return 0


class StockSyntax(unittest.TestCase):
    def routes(self):
        template = (ROOT / 'compatibility-check/runtime/stock-boot-template').read_text().strip()
        for default, target in (('A', 'B'), ('B', 'A')):
            values = dict(bootcmd=backend['BOOT_COMMAND'], boot_normal=backend['NORMAL_ROUTE'],
                          boot_partition='boot' + default, root_partition='rootfs' + default,
                          boot_fastboot='fastboot', setargs_mmc=backend['MMC_BOOT_TEMPLATE'],
                          setargs_nand=template)
            for mode in ('developer', 'compatibility-k2-plus', 'compatibility-k2-pro'):
                yield backend['one_shot_route'](values, target, mode, template, stock_run=True)

    def test_generated_firmware_and_compatibility_handlers_use_supported_syntax(self):
        for route in self.routes():
            backend['validate_stock_route'](route)

    def test_unsupported_syntax_is_rejected(self):
        route = next(self.routes())
        for bad in ('setenv x y && run boot_normal', 'run first || run second',
                    'if run first; then bootm 43000000; fi', 'run first | run second',
                    'bootm 43000000 > output', 'setenv x $(run other)', 'setenv x `run other`',
                    'setenv x "quoted"', 'setenv x ${unclosed', 'run first\nrun second',
                    'echo unexpected', 'run', 'setenv x', 'run ' + 'x' * 1024):
            with self.subTest(command=bad), self.assertRaises(ValueError):
                backend['validate_stock_route'](dict(route, k2_compat_boot=bad))

    def test_invalid_route_cannot_write_a_journal_environment_or_rtc_flag(self):
        arm = backend['arm_one_shot']
        route = dict(next(self.routes()), k2_compat_boot='setenv bootargs value && run boot_normal')
        save, commit, flag = Mock(), Mock(), Mock()
        before = {'fixture': 'unchanged'}
        with patch.dict(arm.__globals__, environment=Mock(return_value=before), commit=commit,
                        one_shot_route=Mock(return_value=route)):
            with self.assertRaisesRegex(ValueError, 'Unsupported syntax'):
                arm('B', 'developer', 'unused', save, stock_run=True, flag=flag)
        save.assert_not_called()
        commit.assert_not_called()
        flag.write_text.assert_not_called()


class RTCRead(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.device = root / "rtc"
        self.device.mkdir()
        self.tree = self.device / "of_node"
        self.tree.mkdir()
        self.board = root / "compatible"
        self.board.write_bytes(b"creality,k2plus\0allwinner,sun8i-t113s\0")
        (self.tree / "compatible").write_bytes(b"allwinner,sun20i-d1-rtc\0allwinner,sun50i-r329-rtc\0")
        (self.tree / "reg").write_bytes(bytes.fromhex("07090000 00000400"))
        self.flag = self.device / "flag"
        self.provider = self.device / "nvmem7"
        self.provider.mkdir()
        self.bank = self.provider / "nvmem"
        self.bank.write_bytes(bytes(32))
        self.read_flag = backend["read_rtc_flag"]
        fixture = patch.dict(self.read_flag.__globals__, RTC_FLAG=self.flag, RTC_BOARD_COMPATIBLE=self.board)
        fixture.start()
        self.addCleanup(fixture.stop)

    def test_legacy_is_used_before_any_device_tree_or_nvmem_reads(self):
        self.board.unlink()
        for value in ("0x0", "0x5f"):
            self.flag.write_text(value + "\n")
            self.assertEqual(self.read_flag(), value)
        self.flag.write_text("0x10\n")
        with self.assertRaisesRegex(ValueError, "Unsupported RTC"):
            self.read_flag()

    def test_legacy_errors_never_trigger_fallback(self):
        fallback = Mock()
        flag = Mock()
        with patch.dict(self.read_flag.__globals__, rtc_nvmem_flag=fallback):
            for error in (PermissionError("denied"), OSError("I/O failure"), FileNotFoundError("disappeared")):
                with self.subTest(error=error):
                    flag.read_text.side_effect = error
                    with self.assertRaises(type(error)):
                        self.read_flag(flag)
            flag.lstat.side_effect = PermissionError("denied")
            with self.assertRaises(PermissionError):
                self.read_flag(flag)
            fallback.assert_not_called()

    def test_missing_legacy_reads_only_qualified_word_on_both_models(self):
        for model in ("k2plus", "k2pro"):
            self.board.write_bytes(f"creality,{model}\0allwinner,sun8i-t113s\0".encode())
            for value in (0, 0x5f):
                with self.subTest(model=model, value=value):
                    bank = bytes([0xff]) * 24 + value.to_bytes(4, "little") + bytes([0xff]) * 4
                    self.bank.write_bytes(bank)
                    self.assertEqual(self.read_flag(), f"0x{value:x}")
                    self.assertEqual(self.bank.read_bytes(), bank)

    def test_developer_cleanup_with_nvmem_only_restores_a_consumed_request(self):
        template = (ROOT / "compatibility-check/runtime/stock-boot-template").read_text().strip()
        original = {"bootcmd": backend["BOOT_COMMAND"], "boot_normal": backend["NORMAL_ROUTE"],
                    "boot_partition": "bootA", "root_partition": "rootfsA",
                    "boot_fastboot": "fastboot", "setargs_nand": template, "protected": "keep",
                    "setargs_mmc": backend["MMC_BOOT_TEMPLATE"]}
        restore = backend["restore_developer_intent"]
        commit = Mock()
        environment = Mock()
        active = bytes(24) + bytes.fromhex("5f000000") + bytes(4)
        with patch.dict(restore.__globals__, boot_device_identity=Mock(return_value="fixture"),
                        environment=environment, commit=commit):
            intent = backend["developer_intent"](
                {"mode": "developer", "slot": "B", "stock_run": True,
                 "environment_sha256": backend["environment_digest"](original)},
                original, template, "fixture")
            observed = dict(original, **intent["armed"])
            environment.return_value = observed
            self.bank.write_bytes(active)
            with self.assertRaisesRegex(ValueError, "still active"):
                restore(intent, "A")
            commit.assert_not_called()
            self.bank.write_bytes(bytes(32))
            self.assertEqual(restore(intent, "A"), original)
            commit.assert_called_once()
            self.assertEqual(commit.call_args.args[:2], (observed, intent["restore"]))
            commit.reset_mock()
            # The flag must still be clear immediately before the environment write.
            def rearm(*args):
                self.bank.write_bytes(active)
                return observed

            environment.side_effect = rearm
            with self.assertRaisesRegex(ValueError, "changed before cleanup"):
                restore(intent, "A")
            commit.assert_not_called()

    def cleanup_routes(self, original, target, template):
        normal = backend['selected'](original)
        root = '/dev/mmcblk0p' + {'A': '6', 'B': '7'}[target]
        routes = [backend['one_shot_route'](original, target, 'developer', template, stock_run=True)]
        for rdinit, arguments in (('setenv rdinit /init; ', 'run setargs_nand'),
                                 ('', ' '.join(x for x in template.split() if x != 'rdinit=${rdinit}'))):
            routes.append(dict(boot_fastboot='run k2_compat_load k2_compat_boot',
                               k2_compat_load=f'sunxi_flash read 43000000 boot{target}',
                               k2_compat_boot=(f'setenv nand_root {root}; setenv rootfstype ext4; '
                                               f'setenv init /sbin/init; {rdinit}{arguments}; '
                                               f'setenv bootargs ${{bootargs}} rw rootwait k2_dev_origin={normal}; '
                                               'bootm 43000000')))
        return routes

    def test_nvmem_cleanup_recognizes_new_and_older_handlers_in_either_slot(self):
        template = (ROOT / 'compatibility-check/runtime/stock-boot-template').read_text().strip()
        clear = backend['clear_developer_route']
        for normal, target in (('A', 'B'), ('B', 'A')):
            original = dict(bootcmd=backend['BOOT_COMMAND'], boot_normal=backend['NORMAL_ROUTE'],
                            boot_partition='boot' + normal, root_partition='rootfs' + normal,
                            boot_fastboot='fastboot', setargs_nand=template,
                            setargs_mmc=backend['MMC_BOOT_TEMPLATE'])
            for route in self.cleanup_routes(original, target, template):
                observed = dict(original, **route)
                commit = Mock()
                with patch.dict(clear.__globals__, environment=Mock(return_value=observed), commit=commit):
                    self.bank.write_bytes(bytes(32))
                    before = self.bank.read_bytes()
                    self.assertEqual(clear(observed, template), original)
                    self.assertEqual(commit.call_args.args[:2], (observed, {key: original.get(key) for key in route}))
                    self.assertEqual(commit.call_args.args[1]['boot_fastboot'], 'fastboot')
                    self.assertEqual(self.bank.read_bytes(), before)
                    commit.reset_mock()
                    self.bank.write_bytes(bytes(24) + bytes.fromhex('5f000000') + bytes(4))
                    with self.assertRaisesRegex(ValueError, 'still active'):
                        clear(observed, template)
                    commit.assert_not_called()
                    self.assertFalse(self.flag.exists())

    def test_fallback_rejects_unqualified_board_or_rtc_region(self):
        for path, value in (
                (self.board, b"allwinner,sun8i-t113s\0"),
                (self.board, b"creality,k2plus\0creality,k2pro\0allwinner,sun8i-t113s\0"),
                (self.board, b"creality,k2plus\0"),
                (self.tree / "compatible", b"allwinner,sun50i-r329-rtc\0"),
                (self.tree / "reg", bytes.fromhex("07080000 00000400")),
                (self.tree / "reg", bytes.fromhex("07090000 00000100")),
                (self.tree / "reg", bytes(4))):
            with self.subTest(path=path.name, value=value):
                original = path.read_bytes()
                path.write_bytes(value)
                with self.assertRaisesRegex(ValueError, "not qualified"):
                    self.read_flag()
                path.write_bytes(original)

    def test_fallback_rejects_invalid_bank_size_and_flag_values(self):
        for bank, error in ((bytes(31), "bank size"), (bytes(33), "bank size"),
                            (bytes(24) + bytes.fromhex("0000005f") + bytes(4), "Unsupported RTC"),
                            (bytes(24) + bytes.fromhex("10000000") + bytes(4), "Unsupported RTC")):
            with self.subTest(bank=bank), self.assertRaisesRegex(ValueError, error):
                self.bank.write_bytes(bank)
                self.read_flag()

    def test_fallback_rejects_missing_ambiguous_or_unsafe_providers(self):
        other = self.device / "nvmem0"
        other.mkdir()
        with self.assertRaisesRegex(ValueError, "provider"):
            self.read_flag()
        other.rmdir()
        self.bank.unlink()
        self.provider.rmdir()
        misleading = self.device / "nvmem-not-numeric"
        misleading.mkdir()
        with self.assertRaisesRegex(ValueError, "provider"):
            self.read_flag()
        self.provider.symlink_to(misleading, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "provider"):
            self.read_flag()
        self.provider.unlink()
        self.provider.touch()
        with self.assertRaisesRegex(ValueError, "provider"):
            self.read_flag()

    def test_fallback_rejects_symlink_bank_and_does_not_write_nvmem(self):
        self.bank.unlink()
        with self.assertRaises(FileNotFoundError):
            self.read_flag()
        outside = self.device.parent / "outside"
        outside.write_bytes(bytes(32))
        self.bank.symlink_to(outside)
        with self.assertRaises(OSError):
            self.read_flag()
        self.assertEqual(outside.read_bytes(), bytes(32))
        self.assertFalse(self.flag.exists())

class BootSelection(unittest.TestCase):
    def setUp(self):
        self.values = {"bootcmd": backend["BOOT_COMMAND"], "boot_normal": backend["NORMAL_ROUTE"],
                       "boot_partition": "bootA", "root_partition": "rootfsA", "protected": "keep", "setargs_mmc": backend["MMC_BOOT_TEMPLATE"]}
        self.writes = []
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.runtime = temporary.name

    def test_startup_uses_slots_validated_by_storage(self):
        main = backend["main"]
        cmdline = Mock()
        cmdline.read_text.return_value = "root=/dev/any-qualified-root k2_dev_origin=B"
        clear = Mock()
        with (patch.object(os, "geteuid", return_value=0),
              patch.object(sys, "argv", ["boot-selection", "confirm-developer-boot", "B", "A"]),
              patch.dict(main.__globals__, Path=lambda _path: cmdline, verify_devices=Mock(),
                         clear_saved_developer_boot=clear, save_developer_startup_report=Mock())):
            main()
            clear.assert_called_once_with("B", "A")
            clear.reset_mock()
            cmdline.read_text.return_value = "root=/dev/any-qualified-root k2_dev_origin=A"
            with self.assertRaisesRegex(ValueError, "Running trial does not match"):
                main()
            clear.assert_not_called()

    def test_startup_report_checks_both_slots_without_recording_identity(self):
        for default, running, root in (("A", "B", "7"), ("B", "A", "6")):
            args = (f"root=/dev/mmcblk0p{root} init=/init rdinit=/rdinit init=/sbin/init "
                    f"k2_dev_origin={default} snum=PRIVATE wifi_mac=PRIVATE")
            report = backend['developer_startup_report'](args, default, running)
            self.assertTrue(report['normal_startup_matches'])
            self.assertNotIn('PRIVATE', str(report))
            for suffix in (' root=/dev/other', ' init=/init', ' rootfstype=ext4', ' k2_dev_origin=C'):
                bad = backend['developer_startup_report'](args + suffix, default, running)
                self.assertFalse(bad['normal_startup_matches'])

    def test_startup_report_is_private_and_keeps_failed_cleanup_visible(self):
        report_path = Path(self.runtime) / 'k2-boot-once.json'
        proc = Mock()
        proc.read_text.return_value = 'root=/dev/mmcblk0p7 init=/sbin/init k2_dev_origin=A snum=PRIVATE'
        save = backend['save_developer_startup_report']
        def paths(name):
            return proc if str(name) == '/proc/cmdline' else report_path if str(name) == '/run/k2-boot-once.json' else Path(name)
        with patch.dict(save.__globals__, Path=paths, environment=lambda: self.values):
            save('A', 'B', handler_cleared=False)
            report = json.loads(report_path.read_text())
            self.assertFalse(report['handler_cleared'])
            self.assertFalse(report['trial_confirmation_passed'])
            save('A', 'B', handler_cleared=True)
            report = json.loads(report_path.read_text())
            self.assertTrue(report['trial_confirmation_passed'])
            self.assertNotIn('PRIVATE', report_path.read_text())
            self.assertEqual(report_path.stat().st_mode & 0o777, 0o600)
            proc.read_text.return_value += ' init=/wrong'
            with self.assertRaisesRegex(ValueError, 'Startup differs'):
                save('A', 'B', handler_cleared=True)
            self.assertFalse(json.loads(report_path.read_text())['trial_confirmation_passed'])
            self.assertEqual(list(Path(self.runtime).iterdir()), [report_path])

    def test_stock_and_trial_share_the_same_saved_intent_cleanup(self):
        clear = backend["clear_saved_developer_boot"]
        intent = {"mode": "developer", "slot": "B"}
        restore = Mock()
        journal = SimpleNamespace(load=Mock(return_value=intent), state_directory=lambda state: state)
        with (patch.dict(sys.modules, pair_transaction=journal),
              patch.dict(clear.__globals__, developer_lock=nullcontext, restore_developer_intent=restore),
              patch.object(sys, "dont_write_bytecode", sys.dont_write_bytecode)):
            for running in ("A", "B"):
                clear("A", running)
            self.assertEqual(restore.call_count, 2)
            self.assertTrue(all(call.args == (intent, "A") for call in restore.call_args_list))
            with self.assertRaisesRegex(ValueError, "Running slot does not match"):
                clear("A", "C")

    def test_cleanup_restores_only_recorded_changes_on_the_original_device(self):
        restore = backend["restore_developer_intent"]
        journal = backend["developer_intent"]
        template = (ROOT / "compatibility-check/runtime/stock-boot-template").read_text().strip()
        self.values.update(boot_fastboot="fastboot", setargs_nand=template)
        original = self.values.copy()
        identity = Mock(return_value="printer-one")
        flag = Mock()
        flag.read_text.return_value = "0x0"
        options = dict(command=self.command, config="/fixture/config", runtime=self.runtime)
        with patch.dict(restore.__globals__, boot_device_identity=identity, RTC_FLAG=flag):
            intent = journal(dict(mode="developer", slot="B", stock_run=True,
                                  environment_sha256=backend["environment_digest"](original)),
                             original, template, options["config"])
            self.values.update(intent["armed"])
            identity.return_value = "printer-two"
            with self.assertRaisesRegex(ValueError, "belongs to another device"):
                restore(intent, "A", **options)
            identity.return_value = "printer-one"
            self.values["protected"] = "unexpected"
            with self.assertRaisesRegex(ValueError, "Unrelated boot environment changed"):
                restore(intent, "A", **options)
            self.values["protected"] = original["protected"]
            flag.read_text.return_value = "0x5f"
            with self.assertRaisesRegex(ValueError, "still active"):
                restore(intent, "A", **options)
            self.assertFalse(self.writes)
            flag.read_text.return_value = "0x0"
            self.assertEqual(restore(intent, "A", **options), original)
            self.assertEqual(self.values, original)
            self.assertEqual(len(self.writes), 1)
            restore(intent, "A", **options)
            self.assertEqual(len(self.writes), 1)

    def test_interrupted_arming_can_restore_only_the_owned_handler(self):
        template = "setenv bootargs root=${nand_root} ro"
        self.values.update(boot_fastboot="fastboot", setargs_nand=template)
        original = self.values.copy()
        intent = []
        flag = Mock()
        flag.read_text.return_value = "0x0"
        flag.write_text.side_effect = OSError("simulated interruption")
        options = dict(command=self.command, config="/fixture/config", runtime=self.runtime, flag=flag)

        def journal(record):
            self.assertEqual(self.values, original)
            self.assertFalse(self.writes)
            intent.append(record)

        with self.assertRaisesRegex(OSError, "simulated interruption"):
            backend["arm_one_shot"]("B", "trial", template, journal, **options)
        flag.write_text.assert_called_once_with("bootloader\n")
        self.assertEqual(len(intent), 1)
        self.assertEqual(set(self.values), set(original))
        self.assertEqual({key for key in original if original[key] != self.values[key]}, {"boot_fastboot"})
        self.values["protected"] = "changed externally"
        with self.assertRaisesRegex(ValueError, "Unrelated boot environment"):
            backend["restore_one_shot"](intent[0], template, **options)
        self.assertEqual(len(self.writes), 1)
        self.values["protected"] = original["protected"]
        backend["restore_one_shot"](intent[0], template, **options)
        self.assertEqual(self.values, original)
        backend["restore_one_shot"](intent[0], template, **options)
        self.assertEqual(len(self.writes), 2)

    def test_developer_boot_rehearses_normal_mmc_startup(self):
        template = (ROOT / "compatibility-check/runtime/stock-boot-template").read_text().strip()
        for normal, target, root in (("A", "B", "7"), ("B", "A", "6")):
            self.values.update(boot_partition="boot" + normal, root_partition="rootfs" + normal,
                               boot_fastboot="fastboot", setargs_nand=template)
            before = self.values.copy()
            for stock_run in (False, True):
                route = backend['one_shot_route'](before, target, 'developer', template, stock_run=stock_run)
                command = ' '.join(route.values()) if stock_run else route
                for setting in (f'setenv boot_partition boot{target}', f'setenv root_partition rootfs{target}',
                                f'setenv mmc_root /dev/mmcblk0p{root}', 'run setargs_mmc'):
                    self.assertIn(setting, command)
                self.assertNotIn('setenv init', command)
                self.assertNotIn('setenv rdinit', command)
                self.assertNotIn('setenv rootfstype', command)
                self.assertIn(f'k2_dev_origin={normal}', command)
                if stock_run:
                    self.assertNotIn('saveenv', command)
                    self.assertNotIn('&&', command)
                    self.assertEqual(route['boot_fastboot'], 'run k2_compat_load k2_compat_boot boot_normal')
                else:
                    self.assertIn('run boot_normal', command)
                    self.assertLess(command.index('saveenv'), command.index('setenv boot_partition'))
                self.assertEqual(self.values, before)
            compatibility = backend['one_shot_route'](before, target, 'compatibility-k2-plus',
                                                       template, stock_run=True)
            self.assertIn('setenv rdinit /init; run setargs_nand;', compatibility['k2_compat_boot'])

    def run_developer_handler(self, normal, target, stock_run, failure=''):
        template = (ROOT / 'compatibility-check/runtime/stock-boot-template').read_text().strip()
        values = dict(self.values, boot_partition='boot' + normal, root_partition='rootfs' + normal,
                      boot_fastboot='fastboot', setargs_nand=template)
        route = backend['one_shot_route'](values, target, 'developer', template, stock_run=stock_run)
        shell = r"""
setenv() {
    key=$1; shift
    [ "$key" != "$fail_variable" ] || return 1
    export "$key=$*"
}
run() { for key in "$@"; do eval "$(printenv "$key")" || return 1; done; }
saveenv() { echo "SAVED $boot_partition $root_partition"; }
sunxi_flash() { echo "LOADED $3 $root_partition"; }
bootm() { echo "STARTUP $bootargs init=/sbin/init"; }
reset() { :; }
"""
        env = dict(PATH=os.defpath, boot_partition='boot' + normal, root_partition='rootfs' + normal,
                   boot_normal=backend['NORMAL_ROUTE'], setargs_mmc=backend['MMC_BOOT_TEMPLATE'],
                   init='/init', rdinit='/rdinit', fail_variable=failure)
        if stock_run:
            env.update(route)
            runner = StockCommands(env, failure)
            return SimpleNamespace(returncode=runner.execute(route['boot_fastboot']),
                                   stdout='\n'.join(runner.events), stderr='')
        else:
            shell += route
        return subprocess.run(['/bin/sh', '-c', shell], env=env, text=True, capture_output=True)

    def test_handler_executes_normal_pair_without_saving_trial_selectors(self):
        for normal, target, root in (('A', 'B', '7'), ('B', 'A', '6')):
            for stock_run in (False, True):
                result = self.run_developer_handler(normal, target, stock_run)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f'LOADED boot{target} rootfs{target}', result.stdout)
                self.assertIn(f'root=/dev/mmcblk0p{root}', result.stdout)
                self.assertIn('init=/init rdinit=/rdinit', result.stdout)
                self.assertTrue(result.stdout.strip().endswith('init=/sbin/init'))
                self.assertNotIn('rootfstype=', result.stdout)
                if stock_run:
                    self.assertNotIn('SAVED', result.stdout)
                else:
                    self.assertIn(f'SAVED boot{normal} rootfs{normal}', result.stdout)
                    self.assertNotIn(f'SAVED boot{target}', result.stdout)

    def test_handler_does_not_boot_after_failed_argument_preparation(self):
        for stock_run in (False, True):
            for variable in ('boot_partition', 'root_partition', 'mmc_root', 'bootargs'):
                result = self.run_developer_handler('A', 'B', stock_run, variable)
                self.assertNotIn('LOADED', result.stdout)
                self.assertNotIn('STARTUP', result.stdout)

    def test_stock_handler_stops_before_loading_when_marker_assignment_fails(self):
        result = self.run_developer_handler('A', 'B', True, 'marker')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('LOADED', result.stdout)
        self.assertNotIn('STARTUP', result.stdout)

    def test_stock_parser_keeps_shell_operators_as_setenv_arguments(self):
        runner = StockCommands({'boot_normal': 'bootm 43000000'})
        runner.execute('setenv boot_partition bootB && run boot_normal')
        self.assertEqual(runner.values['boot_partition'], 'bootB && run boot_normal')
        self.assertEqual(runner.events, [])

    def test_developer_boot_rejects_unqualified_mmc_templates(self):
        self.values['boot_fastboot'] = 'fastboot'
        for template in ('', backend['MMC_BOOT_TEMPLATE'] + '; saveenv',
                         backend['MMC_BOOT_TEMPLATE'].replace('root=${mmc_root}', 'root=/dev/other')):
            self.values['setargs_mmc'] = template
            with self.assertRaisesRegex(ValueError, 'Unqualified MMC'):
                backend['one_shot_route'](self.values, 'B', 'developer', 'unused', stock_run=True)
            self.assertFalse(self.writes)

    def test_arming_rejects_active_rtc_flag_and_trial_of_default_slot(self):
        template = "setenv bootargs root=${nand_root} ro"
        self.values.update(boot_fastboot="fastboot", setargs_nand=template)
        journal = Mock()
        flag = Mock()
        flag.read_text.return_value = "0x5f"
        options = dict(command=self.command, config="/fixture/config", runtime=self.runtime, flag=flag)
        for slot, error in (("A", "does not match"), ("B", "already active")):
            with self.subTest(slot=slot), self.assertRaisesRegex(ValueError, error):
                backend["arm_one_shot"](slot, "trial", template, journal, **options)
        self.assertFalse(self.writes)
        journal.assert_not_called()
        flag.write_text.assert_not_called()

    def test_saved_prechange_developer_handler_can_still_be_restored(self):
        template = (ROOT / 'compatibility-check/runtime/stock-boot-template').read_text().strip()
        self.values.update(boot_fastboot='fastboot', setargs_nand=template)
        before = self.values.copy()
        restore = backend['restore_developer_intent']
        flag = Mock()
        flag.read_text.return_value = '0x0'
        identity = Mock(return_value='fixture-device')
        with patch.dict(restore.__globals__, boot_device_identity=identity, RTC_FLAG=flag):
            intent = backend['developer_intent'](
                dict(mode='developer', slot='B', stock_run=True,
                     environment_sha256=backend['environment_digest'](before)),
                before, template, '/fixture/config')
            intent['armed']['k2_compat_boot'] = (
                'setenv nand_root /dev/mmcblk0p7; setenv rootfstype ext4; '
                'setenv init /sbin/init; setenv rdinit /init; run setargs_nand; '
                'setenv bootargs ${bootargs} rw rootwait k2_dev_origin=A; bootm 43000000')
            self.values.update(intent['armed'])
            restore(intent, 'A', command=self.command, config='/fixture/config', runtime=self.runtime)
        self.assertEqual(self.values, before)

    def test_recorded_mmc_handler_with_shell_operators_can_still_be_restored(self):
        template = (ROOT / 'compatibility-check/runtime/stock-boot-template').read_text().strip()
        self.values.update(boot_fastboot='fastboot', setargs_nand=template)
        before = self.values.copy()
        restore = backend['restore_developer_intent']
        flag = Mock()
        flag.read_text.return_value = '0x0'
        with patch.dict(restore.__globals__, boot_device_identity=lambda _: 'fixture', RTC_FLAG=flag):
            intent = backend['developer_intent'](
                dict(mode='developer', slot='B', stock_run=True,
                     environment_sha256=backend['environment_digest'](before)),
                before, template, '/fixture/config')
            intent['armed'] = {
                'boot_fastboot': 'run k2_compat_load k2_compat_boot',
                'k2_compat_load': 'setenv boot_partition bootB && setenv root_partition rootfsB && '
                                  'setenv mmc_root /dev/mmcblk0p7 && run setargs_mmc',
                'k2_compat_boot': 'setenv bootargs ${bootargs} k2_dev_origin=A && run boot_normal',
            }
            self.values.update(intent['armed'])
            restore(intent, 'A', command=self.command, config='/fixture/config', runtime=self.runtime)
        self.assertEqual(self.values, before)

    def test_maintenance_arming_preserves_default_and_waits_for_rtc_consumption(self):
        template = "setenv bootargs root=${nand_root} ro"
        self.values.update(boot_fastboot="fastboot", setargs_nand=template)
        original = self.values.copy()
        intent = []
        flag = Mock()
        flag.read_text.side_effect = ["0x0", "0x0", "0x5f", "0x5f", "0x0"]
        options = dict(command=self.command, config="/fixture/config", runtime=self.runtime, flag=flag)
        backend["arm_one_shot"]("A", "maintenance", template, intent.append, **options)
        self.assertEqual(backend["selected"](self.values), "A")
        self.assertIn("k2_maintenance=1", self.values["boot_fastboot"])
        with self.assertRaisesRegex(ValueError, "still active"):
            backend["restore_one_shot"](intent[0], template, **options)
        self.assertEqual(len(self.writes), 1)
        # Simulate the bootloader consuming the request and restoring the handler.
        self.values["boot_fastboot"] = "fastboot"
        backend["restore_one_shot"](intent[0], template, **options)
        self.assertEqual(self.values, original)
        self.assertEqual(len(self.writes), 1)

    def legacy_developer_changes(self, stock_run):
        if stock_run:
            return dict(boot_fastboot='run k2_compat_load k2_compat_boot',
                        k2_compat_load='sunxi_flash read 43000000 bootB',
                        k2_compat_boot=(
                            'setenv nand_root /dev/mmcblk0p7; setenv rootfstype ext4; '
                            'setenv init /sbin/init; setenv rdinit /init; run setargs_nand; '
                            'setenv bootargs ${bootargs} rw rootwait k2_dev_origin=A; bootm 43000000'))
        return dict(boot_fastboot=(
            'if setenv boot_fastboot fastboot; then if saveenv; then '
            'if sunxi_flash read 43000000 bootB; then '
            'if setenv nand_root /dev/mmcblk0p7; then '
            'setenv rootfstype ext4; setenv init /sbin/init; setenv rdinit /init; '
            'if run setargs_nand; then '
            'if setenv bootargs ${bootargs} rw rootwait k2_dev_origin=A; then bootm 43000000; fi; '
            'fi; fi; fi; fi; fi; reset'))

    def test_legacy_journals_restore_prechange_developer_routes(self):
        template = (ROOT / 'compatibility-check/runtime/stock-boot-template').read_text().strip()
        self.values.update(boot_fastboot='fastboot', setargs_nand=template)
        before = self.values.copy()
        flag = Mock()
        flag.read_text.return_value = '0x0'
        for stock_run in (False, True):
            with self.subTest(stock_run=stock_run):
                intent = dict(slot='B', mode='developer',
                              environment_sha256=backend['environment_digest'](before))
                if stock_run:
                    intent['stock_run'] = True
                self.values.update(self.legacy_developer_changes(stock_run))
                backend['restore_one_shot'](intent, template, command=self.command,
                                           config='/fixture/config', runtime=self.runtime, flag=flag)
                self.assertEqual(self.values, before)
                writes = len(self.writes)
                backend['restore_one_shot'](intent, template, command=self.command,
                                           config='/fixture/config', runtime=self.runtime, flag=flag)
                self.assertEqual(len(self.writes), writes)

    def test_legacy_route_recognition_keeps_ownership_and_rtc_guards(self):
        template = (ROOT / 'compatibility-check/runtime/stock-boot-template').read_text().strip()
        self.values.update(boot_fastboot='fastboot', setargs_nand=template)
        before = self.values.copy()
        flag = Mock()
        for stock_run in (False, True):
            intent = dict(slot='B', mode='developer',
                          environment_sha256=backend['environment_digest'](before))
            if stock_run:
                intent['stock_run'] = True
            legacy = self.legacy_developer_changes(stock_run)
            for fault, message in [('handler', 'Unrecognized'), ('rtc', 'still active'),
                                   ('environment', 'Unrelated')]:
                with self.subTest(stock_run=stock_run, fault=fault):
                    self.values.clear()
                    self.values.update(before, **legacy)
                    flag.read_text.return_value = '0x5f' if fault == 'rtc' else '0x0'
                    if fault == 'handler':
                        self.values['k2_compat_boot' if stock_run else 'boot_fastboot'] += '; unexpected'
                    if fault == 'environment':
                        self.values['protected'] = 'changed'
                    with self.assertRaisesRegex(ValueError, message):
                        backend['restore_one_shot'](intent, template, command=self.command,
                                                   config='/fixture/config', runtime=self.runtime, flag=flag)
                    self.assertFalse(self.writes)

    def test_shared_compatibility_route_can_arm_and_restore_either_inactive_slot(self):
        for normal, target, model, root in (("A", "B", "k2-plus", "7"), ("B", "A", "k2-pro", "6")):
            with self.subTest(normal=normal):
                template = (ROOT / "compatibility-check/runtime/stock-boot-template").read_text().strip()
                self.values.update(boot_partition="boot" + normal, root_partition="rootfs" + normal,
                                   boot_fastboot="fastboot", setargs_nand=template)
                original = self.values.copy()
                intent = []
                flag = Mock()
                flag.read_text.side_effect = ["0x0", "0x0", "0x5f", "0x0"]
                options = dict(command=self.command, config="/fixture/config", runtime=self.runtime, flag=flag)
                mode = "compatibility-" + model
                with self.assertRaisesRegex(ValueError, "inactive slot"):
                    backend["one_shot_route"](original, normal, mode, template)
                backend["arm_one_shot"](target, mode, template, intent.append, **options)
                route = self.values["boot_fastboot"]
                self.assertIn(f"sunxi_flash read 43000000 boot{target}", route)
                self.assertIn(f"setenv nand_root /dev/mmcblk0p{root}", route)
                self.assertIn("setenv rootfstype squashfs; setenv init /sbin/init; setenv rdinit /init; if run setargs_nand", route)
                self.assertIn(f"${{bootargs}} ro rootwait k2_compatibility=1 k2_compat_model={model}", route)
                self.assertEqual(backend["selected"](self.values), normal)
                backend["restore_one_shot"](intent[0], template, **options)
                self.assertEqual(self.values, original)

    def test_stock_run_trial_preserves_and_restores_the_original_environment(self):
        template = (ROOT / 'compatibility-check/runtime/stock-boot-template').read_text().strip()
        for model in ('k2-plus', 'k2-pro', 'k2'):
            for normal, target, root in (('A', 'B', '7'), ('B', 'A', '6')):
                with self.subTest(model=model, normal=normal):
                    self.values.update(boot_fastboot='fastboot', setargs_nand=template,
                                       boot_partition='boot' + normal, root_partition='rootfs' + normal)
                    original = self.values.copy()
                    intents = []
                    flag = Mock()
                    flag.read_text.side_effect = ['0x0', '0x0', '0x5f', '0x0', '0x0']
                    options = dict(command=self.command, config='/fixture/config', runtime=self.runtime, flag=flag)
                    backend['arm_one_shot'](target, 'compatibility-' + model, template, intents.append,
                                            stock_run=True, **options)
                    self.assertEqual(self.values['boot_fastboot'], 'run k2_compat_load k2_compat_boot')
                    self.assertEqual(self.values['k2_compat_load'], f'sunxi_flash read 43000000 boot{target}')
                    self.assertIn(f'setenv nand_root /dev/mmcblk0p{root}; setenv rootfstype squashfs; setenv init /sbin/init; '
                                  'setenv rdinit /init; run setargs_nand;', self.values['k2_compat_boot'])
                    self.assertIn(f'${{bootargs}} ro rootwait k2_compatibility=1 k2_compat_model={model}',
                                  self.values['k2_compat_boot'])
                    self.assertEqual(backend['selected'](self.values), normal)
                    self.values['k2_compat_load'] = 'unexpected handler'
                    with self.assertRaisesRegex(ValueError, 'Unrecognized temporary boot route'):
                        backend['restore_one_shot'](intents[0], template, **options)
                    self.values['k2_compat_load'] = f'sunxi_flash read 43000000 boot{target}'
                    backend['restore_one_shot'](intents[0], template, **options)
                    self.assertEqual(self.values, original)

    def command(self, args):
        if args[0] == backend["FW_PRINTENV"]:
            return "\n".join(f"{key}={value}" for key, value in self.values.items())
        batch = Path(args[-1]).read_text().splitlines()
        self.writes.append(batch)
        for line in batch:
            key, separator, value = line.partition(" ")
            if separator:
                self.values[key] = value
            else:
                self.values.pop(key, None)
        return ""

    def promote(self, slot):
        backend["promote"](slot, self.command, "/fixture/config", self.runtime)

    def test_kernel_and_root_change_in_the_same_batch(self):
        self.promote("B")
        self.assertEqual(self.writes, [["boot_partition bootB", "root_partition rootfsB"]])
        self.assertEqual(self.values["protected"], "keep")
        self.assertEqual(backend["selected"](self.values), "B")
        self.promote("B")
        self.assertEqual(len(self.writes), 1)

    def test_mismatched_route_or_selectors_reject_without_writing(self):
        for changes in ({"root_partition": "rootfsB"}, {"boot_normal": "unsupported"}):
            with self.subTest(changes=changes):
                original = self.values.copy()
                self.values.update(changes)
                with self.assertRaises(ValueError):
                    self.promote("B")
                self.values = original
        self.assertFalse(self.writes)

    def test_unrelated_environment_change_fails_readback(self):
        def command(args):
            result = self.command(args)
            if args[0] == backend["FW_SETENV"]:
                self.values["protected"] = "altered"
            return result

        with self.assertRaisesRegex(ValueError, "readback differs"):
            backend["promote"]("B", command, "/fixture/config", self.runtime)

    def test_one_shot_restores_stock_handler_before_transient_slot_arguments(self):
        template = "setenv bootargs console=ttyS0 root=${nand_root} ro"
        self.values.update(boot_fastboot="fastboot", setargs_nand=template)
        route = backend["one_shot_route"](self.values, "B", "maintenance", template)
        self.assertTrue(route.startswith("if setenv boot_fastboot fastboot; then if saveenv; then "))
        self.assertIn("sunxi_flash read 43000000 bootB", route)
        self.assertIn("setenv nand_root /dev/mmcblk0p7", route)
        self.assertIn("k2_maintenance=1; then bootm", route)
        self.assertTrue(route.endswith("reset"))
        trial = backend["one_shot_route"](self.values, "A", "trial", template)
        self.assertIn("setenv nand_root /dev/mmcblk0p6", trial)
        self.assertNotIn("k2_maintenance", trial)
        self.assertIn("k2_update_trial=1; then bootm", trial)
        for values, qualified in ((dict(self.values, boot_fastboot="custom"), template),
                                  (self.values, "unqualified")):
            with self.assertRaises(ValueError):
                backend["one_shot_route"](values, "B", "trial", qualified)

    def test_failed_environment_restore_or_load_cannot_launch_the_candidate(self):
        template = "setenv bootargs root=${nand_root} ro"
        self.values.update(boot_fastboot="fastboot", setargs_nand=template)
        route = backend["one_shot_route"](self.values, "B", "maintenance", template)
        fixture = """
setenv() { printf 'set %s\\n' "$1"; [ "$FAIL_STAGE" != "$1" ]; }
saveenv() { printf 'save\\n'; [ "$FAIL_STAGE" != save ]; }
sunxi_flash() { printf 'read\\n'; [ "$FAIL_STAGE" != read ]; }
run() { printf 'args\\n'; }
bootm() { printf 'boot\\n'; }
reset() { printf 'reset\\n'; }
"""
        for stage, expected in (
            ("boot_fastboot", ["set boot_fastboot", "reset"]),
            ("save", ["set boot_fastboot", "save", "reset"]),
            ("read", ["set boot_fastboot", "save", "read", "reset"]),
            ("nand_root", ["set boot_fastboot", "save", "read", "set nand_root", "reset"]),
            ("bootargs", ["set boot_fastboot", "save", "read", "set nand_root", "args",
                          "set bootargs", "reset"]),
            ("", ["set boot_fastboot", "save", "read", "set nand_root", "args",
                  "set bootargs", "boot", "reset"]),
        ):
            with self.subTest(stage=stage):
                result = subprocess.run(["sh", "-c", f'FAIL_STAGE="$1"\n{fixture}\n{route}', "test", stage],
                                        check=True, capture_output=True, text=True)
                self.assertEqual(result.stdout.splitlines(), expected)
