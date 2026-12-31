"""Exercise update ordering without opening a block device or changing boot selection."""
from contextlib import nullcontext
import hashlib
import os
import runpy
from pathlib import Path
import stat
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "platform/update"), str(ROOT / "shared")]
import maintenance_screen
import firmware_ram as ram
import firmware_handoff as handoff


class FirmwareFailurePresentation(unittest.TestCase):
    def test_normal_ram_entrypoint_reports_failure_without_invented_boot_target(self):
        with patch.object(os, 'getpid', return_value=12345), patch.object(os, 'getppid', return_value=23456), \
                patch.object(maintenance_screen, 'show') as show:
            with self.assertRaisesRegex(ValueError, 'Expected installer init'):
                runpy.run_path(str(ROOT / 'platform/update/firmware_ram.py'), run_name='__main__')
        self.assertEqual(show.call_args.args, ('failed',))
        self.assertEqual(show.call_args.kwargs, {'reason': 'preflight', 'report': None})

    def test_failure_frame_has_one_safe_instruction_and_report_name(self):
        from PIL import ImageDraw
        original = ImageDraw.ImageDraw.text
        for case in ({'reason': 'hardware', 'report': '/mnt/UDISK/K2-upgrade.log'},
                     {'reason': 'write-rootfs', 'report': '/mnt/UDISK/.k2-unlocked/update/reports/example',
                      'installed_slot': 'A', 'next_slot': 'B'},
                     {'reason': 'preflight', 'report': None, 'installed_slot': 'A', 'next_slot': 'A'}):
            with self.subTest(case=case):
                labels = []
                def capture(draw, xy, message, *args, **kwargs):
                    labels.append(message)
                    return original(draw, xy, message, *args, **kwargs)
                with patch.object(ImageDraw.ImageDraw, 'text', capture):
                    frame = maintenance_screen.frame('failed', **case)
                text = ' '.join(labels)
                self.assertEqual(frame.size, (800, 480))
                self.assertEqual(text.count('Firmware upgrade failed'), 1)
                self.assertEqual(text.count('Power-cycle the printer to exit maintenance.'), 1)
                self.assertEqual(text.count('Please report this issue on GitHub'), 1)
                self.assertNotIn('return to Creality', text)
                self.assertNotIn('return to your previous', text)
                self.assertNotIn('Failure details saved in', text)
                if case['reason'] == 'hardware':
                    self.assertEqual(text.count('Hardware check failed.'), 1)
                    self.assertEqual(text.count('K2-upgrade.log'), 1)
                    self.assertNotIn('K2-update-report.txt', text)
                elif case['reason'] == 'write-rootfs':
                    self.assertEqual(text.count('update-report.zip'), 1)
                else:
                    self.assertNotIn('from UDISK', text)


class FirmwareProgressPresentation(unittest.TestCase):
    def test_measured_fill_and_indeterminate_segment(self):
        first = maintenance_screen.frame('preparing', animation=0.2)
        second = maintenance_screen.frame('preparing', animation=0.9)
        self.assertNotEqual(first.tobytes(), second.tobytes())
        # Exact original printer and wordmark; only the tagline is replaced.
        for region in ((0, 0, 300, 320), (300, 100, 800, 190)):
            self.assertEqual(first.crop(region).tobytes(),
                             maintenance_screen.artwork().crop(region).tobytes())
        measured = maintenance_screen.frame('writing', fraction=0.5)
        self.assertEqual(measured.getpixel((300, 388)), (235, 238, 242))
        self.assertEqual(measured.getpixel((600, 388)), (55, 62, 72))

    def test_distinct_payload_phase_labels_and_fraction(self):
        display = maintenance_screen.ProgressDisplay()
        with patch.object(display, 'update') as update:
            display.transfer('rootfs.ext4', 'source', 0, 100)
            update.assert_called_with('writing', detail='Checking system image')
            display.transfer('rootfs.ext4', 'write', 46, 100)
            update.assert_called_with('writing', detail='System image · 46%', fraction=0.46)
            display.transfer('rootfs.ext4', 'sync', 0, 100)
            update.assert_called_with('writing', detail='Saving system image')
            display.transfer('boot.img', 'readback', 81, 100)
            update.assert_called_with('verifying', detail='Boot image · 81%', fraction=0.81)

    def test_unavailable_display_and_blocked_render_do_not_block_transfer(self):
        from threading import Event
        started, unblock = Event(), Event()
        def render(*args, **kwargs):
            started.set()
            unblock.wait(timeout=3)
        display = maintenance_screen.ProgressDisplay()
        with patch.object(maintenance_screen, 'show', side_effect=render):
            try:
                display.update('preparing')
                self.assertTrue(started.wait(timeout=1))
                display.transfer('rootfs.ext4', 'write', 50, 100)
                self.assertEqual(display.state[1]['fraction'], 0.5)
                self.assertFalse(display.finish())
            finally:
                unblock.set()
                display.thread.join(timeout=1)
        self.assertFalse(display.thread.is_alive())

    def test_slow_worker_keeps_final_failure_message_queued(self):
        from threading import Event
        started, unblock = Event(), Event()
        def render(stage, **kwargs):
            if stage != 'failed':
                started.set()
                unblock.wait(timeout=3)
        display = maintenance_screen.ProgressDisplay()
        details = {'reason': 'hardware', 'report': '/mnt/UDISK/K2-upgrade.log'}
        with patch.object(maintenance_screen, 'show', side_effect=render) as show:
            try:
                display.update('checking')
                self.assertTrue(started.wait(timeout=1))
                self.assertFalse(display.finish('failed', **details))
                self.assertEqual(display.final_state, ('failed', details))
            finally:
                unblock.set()
                display.thread.join(timeout=1)
            show.assert_called_with('failed', **details)

    def test_deferred_failure_runs_only_after_original_process_exits(self):
        with patch.object(maintenance_screen.os, 'getppid', side_effect=[5, 1, 1]), \
                patch.object(maintenance_screen.time, 'sleep'), patch.object(maintenance_screen, 'show') as show:
            maintenance_screen.show_failure_after_exit(5, 'hardware', '/mnt/UDISK/K2-upgrade.log')
        show.assert_called_once_with('failed', reason='hardware', report='/mnt/UDISK/K2-upgrade.log')

    def test_detached_render_survives_failed_parent_exit(self):
        import subprocess
        import time
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            marker = root / 'terminal-message'
            # Exercise the real child launch and process lifetime without
            # opening a framebuffer in the host test environment.
            source = (ROOT / 'platform/update/maintenance_screen.py').read_text()
            source += f"\ndef show(stage, **details):\n    Path({str(marker)!r}).write_text(stage + ':' + details['reason'])\n"
            (root / 'maintenance_screen.py').write_text(source)
            subprocess.run([sys.executable, '-EBs', '-c',
                            'from maintenance_screen import defer_failure; defer_failure("hardware", None)'],
                           cwd=root, check=True, timeout=3)
            limit = time.monotonic() + 5
            while not marker.exists() and time.monotonic() < limit:
                time.sleep(0.05)
            self.assertEqual(marker.read_text(), 'failed:hardware')

    def test_failure_timeout_starts_one_detached_render_and_keeps_error(self):
        with patch.object(os, 'getpid', return_value=12345), patch.object(os, 'getppid', return_value=23456), \
                patch.object(maintenance_screen.ProgressDisplay, 'finish', return_value=False), \
                patch.object(maintenance_screen.ProgressDisplay, 'update'), \
                patch.object(maintenance_screen, 'defer_failure') as deferred:
            with self.assertRaisesRegex(ValueError, 'Expected installer init'):
                runpy.run_path(str(ROOT / 'platform/update/firmware_ram.py'), run_name='__main__')
        deferred.assert_called_once_with('preflight', None)

    def test_successful_finish_renders_restarting_status(self):
        display = maintenance_screen.ProgressDisplay()
        with patch.object(maintenance_screen, 'show') as render:
            display.update('checking')
            self.assertTrue(display.finish('restarting'))
        self.assertEqual(render.call_args.args, ('restarting',))

    def test_updater_uses_exact_existing_artwork_and_font(self):
        pack = runpy.run_path(str(ROOT / 'platform/update/pack-firmware-ram.py'))
        verify = runpy.run_path(str(ROOT / 'platform/update/verify-firmware-updater.py'))
        files = {'installer/' + name: path.read_bytes()
                 for name, path in pack['PACK']['artwork_files']().items()}
        files['installer/maintenance_screen.py'] = (ROOT / 'platform/update/maintenance_screen.py').read_bytes()
        verify['verify_display_assets'](files)
        for name in ('splash.png', 'NotoSans-Regular.ttf', 'Noto-LICENSE'):
            self.assertEqual(files['installer/' + name],
                             (ROOT / 'compatibility-check/assets' / name).read_bytes())
        files['installer/splash.png'] = b'stale'
        with self.assertRaisesRegex(ValueError, 'missing or stale maintenance artwork'):
            verify['verify_display_assets'](files)

    def test_progress_observer_cannot_interrupt_actual_write_and_verify(self):
        import pair_transaction as transaction
        import pair_storage
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / 'source'
            target = Path(temporary) / 'target'
            data = os.urandom(pair_storage.CHUNK + 17)
            source.write_bytes(data)
            source.chmod(0o600)
            target.write_bytes(bytes(len(data)))
            events = []
            def observe(phase, done, total):
                events.append((phase, done, total))
                raise OSError('display unavailable')
            def open_block(name, normal_slot=None):
                self.assertEqual(name, 'bootB')
                return os.open(target, os.O_RDWR if normal_slot else os.O_RDONLY)
            with patch.object(pair_storage, 'block_open', side_effect=open_block):
                transaction.write_payload('bootB', 'A', source, len(data),
                                          hashlib.sha256(data).hexdigest(), observe=observe)
            self.assertEqual(data, target.read_bytes())
            phases = [phase for phase, _, _ in events]
            self.assertEqual(list(dict.fromkeys(phases)), ['source', 'write', 'sync', 'readback'])
            for phase in ('write', 'readback'):
                amounts = [done for name, done, _ in events if name == phase]
                self.assertEqual(amounts, sorted(amounts))
                self.assertEqual(amounts[0], 0)
                self.assertEqual(amounts[-1], len(data))


class FirmwareRAM(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.stage = Path(work.name)
        self.target = dict(model='k2-plus', assembly='a' * 64, kernel='6.18', files={'boot.img': 'b' * 64, 'rootfs.ext4': 'c' * 64})
        display = patch.object(ram, 'screen')
        display.start()
        self.addCleanup(display.stop)
        self.config = self.enterContext(patch.object(ram, 'firmware_config'))

    def test_upgrade_uses_its_own_preparation_heading(self):
        with patch.object(ram.os, 'getpid', return_value=2), patch.object(ram.os, 'getppid', return_value=2):
            with self.assertRaisesRegex(ValueError, 'Expected installer init'):
                ram.main()
        ram.screen.update.assert_called_once_with('checking')
        self.assertEqual(maintenance_screen.HEADINGS['preparing'], 'Preparing firmware')
        self.assertEqual(maintenance_screen.HEADINGS['checking'], 'Checking compatibility')

    def test_slot_origin(self):
        for slot, minor in [('A', 6), ('B', 7)]:
            args = f'root=/dev/mmcblk0p{minor} k2_maintenance=1 k2_archive=hash'
            self.assertEqual(ram.source_slot(args, 'hash'), slot)
            for bad in [args + ' root=/dev/mmcblk0p6', args.replace('hash', 'wrong'),
                        args.replace('maintenance=1', 'maintenance=0')]:
                with self.assertRaises(ValueError):
                    ram.source_slot(bad, 'hash')

    def test_unsafe_zip_rejected_before_kernel_load(self):
        archive = self.stage / 'firmware.zip'
        archive.write_bytes(b'zip')
        archive.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'Unsafe firmware ZIP'):
            handoff.load(self.stage, archive, '')
        archive.chmod(0o600)
        with patch.object(os, 'geteuid', return_value=os.geteuid() + 1), self.assertRaisesRegex(ValueError, 'Unsafe'):
            handoff.load(self.stage, archive, '')
        with self.assertRaisesRegex(ValueError, 'Firmware ZIP changed'):
            handoff.load(self.stage, archive, '')
        os.link(archive, self.stage / 'other')
        with self.assertRaisesRegex(ValueError, 'Unsafe firmware ZIP'):
            handoff.load(self.stage, archive, '')

    def test_secure_memory(self):
        tree = bytearray(40)
        struct.pack_into('>I', tree, 16, 40)
        for start, size in [(0, 0), (0x41900001, 0x700000), (0x41900000, 0x6fffff)]:
            with self.assertRaises(ValueError):
                handoff.verify_reservations(tree + struct.pack('>QQ', start, size) + bytes(16))
        handoff.verify_reservations(tree + struct.pack('>QQ', 0x41900000, 0x700000) + bytes(16))

    def slot_roots(self):
        stock, k2 = self.stage / 'stock', self.stage / 'k2'
        (stock / 'usr/bin').mkdir(parents=True)
        for name in ('keybox', 'get_sn_mac.sh'):
            (stock / 'usr/bin' / name).touch()
        k2.mkdir()
        (k2 / 'base.squashfs').touch()
        (k2 / 'writable.ext4').write_bytes(b'old overlay')
        return stock, k2

    def test_preflight_reserves_only_image_space_and_margin(self):
        stock, k2 = self.slot_roots()
        required = sum(ram.SIZES.values()) + (32 << 20)
        for slot, fallback in [('A', 'B'), ('B', 'A')]:
            roots = {slot: k2, fallback: stock}
            with patch.object(ram, 'inspect_root', side_effect=lambda name: nullcontext(roots[name])), \
                    patch.object(ram.shutil, 'disk_usage') as usage:
                usage.return_value.free = required + 1
                ram.check_installation(slot, fallback, self.stage)
                self.assertFalse((self.stage / 'previous-writable.ext4').exists())
                usage.return_value.free = required - 1
                with self.assertRaisesRegex(ValueError, 'Insufficient'):
                    ram.check_installation(slot, fallback, self.stage)

    def test_preflight_checks_both_slot_identities(self):
        stock, k2 = self.slot_roots()
        with patch.object(ram, 'inspect_root', side_effect=lambda name: nullcontext(stock if name == 'A' else k2)):
            with self.assertRaisesRegex(ValueError, 'Creality fallback'):
                ram.check_installation('A', 'B', self.stage)
            (k2 / 'writable.ext4').unlink()
            (k2 / 'writable.ext4').symlink_to('base.squashfs')
            with self.assertRaisesRegex(ValueError, 'K2 overlay'):
                ram.check_installation('B', 'A', self.stage)

    def test_damaged_second_member_stops_before_selection(self):
        archive = self.stage / 'firmware.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('boot.img', b'boot')
            z.writestr('rootfs.ext4', b'fake')
        os.chmod(archive, 0o600)
        self.target['sha256'] = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.target['files']['boot.img'] = hashlib.sha256(b'boot').hexdigest()
        with patch.object(ram, 'SIZES', {'boot.img': 4, 'rootfs.ext4': 4}), self.assertRaises(ValueError):
            ram.extract(self.stage, self.target)
        self.assertFalse((self.stage / 'pending.json').exists())

    def test_verifies_fallback_before_writing(self):
        storage = Mock()
        storage.default_slot.return_value = 'B'
        with self.assertRaises(ValueError):
            ram.install(storage, self.stage, self.target, 'B', 'B', Mock(), Mock())
        storage.write_and_verify.assert_not_called()
        self.config.reset.assert_not_called()

    def test_failed_backup_prevents_slot_changes(self):
        storage, select, trial = Mock(), Mock(), Mock()
        storage.default_slot.return_value = 'B'
        self.config.backup.side_effect = OSError('full')
        with self.assertRaises(OSError):
            ram.install(storage, self.stage, self.target, 'B', 'B', select, trial)
        self.assertEqual(ram.log.reason, 'config-backup')
        select.assert_not_called()
        storage.write_and_verify.assert_not_called()
        self.config.reset.assert_not_called()
        trial.assert_not_called()

    def test_failed_reset_never_arms_trial(self):
        storage, trial = Mock(), Mock()
        storage.default_slot.side_effect = ['B', 'A', 'A']
        self.config.reset.side_effect = ValueError('backup changed')
        with self.assertRaises(ValueError):
            ram.install(storage, self.stage, self.target, 'B', 'B', Mock(), trial)
        self.assertEqual(ram.log.reason, 'config-reset')
        self.assertEqual(storage.write_and_verify.call_count, 2)
        self.assertFalse((self.stage / 'verified.json').exists())
        trial.assert_not_called()

    def test_write_failure_leaves_stock_selected(self):
        storage = Mock()
        storage.default_slot.side_effect = ['B', 'A']
        storage.write_and_verify.side_effect = OSError('readback')
        trial = Mock()
        select = Mock()
        with self.assertRaises(OSError):
            ram.install(storage, self.stage, self.target, 'B', 'B', select, trial)
        self.assertEqual(ram.log.reason, 'write-rootfs')
        select.assert_called_once_with('A')
        self.config.reset.assert_not_called()
        trial.assert_not_called()
        self.assertFalse((self.stage / 'verified.json').exists())

    def test_same_slot_readback_then_one_shot(self):
        for slot, fallback in [('A', 'B'), ('B', 'A')]:
            folder = self.stage / slot
            folder.mkdir(mode=0o700)
            actions = []
            self.config.backup.side_effect = lambda path: actions.append(('backup', path))
            self.config.reset.side_effect = lambda path, saved, merged: actions.append(('reset', path))
            storage = Mock()
            storage.default_slot.return_value = fallback
            storage.write_and_verify.side_effect = lambda dest, name, *_, **kwargs: actions.append((dest, name))
            handoff.start_upgrade_log(self.stage)
            with patch.object(ram, 'log', ram.UpdateLog()) as log:
                log.start(self.stage)
                try:
                    ram.install(storage, folder, self.target, slot, fallback,
                                lambda arg: actions.append(('fallback', arg)), lambda arg: actions.append(('trial', arg)))
                finally:
                    log.close()
            data = (self.stage / 'K2-upgrade.log').read_text()
            self.assertEqual(data.count('Starting firmware upgrade'), 1)
            self.assertIn(f'One-time boot armed for {slot}', data)
            self.assertNotIn(f'One-time boot armed for {fallback}', data)
            self.assertLess(data.index('boot.img readback verified'), data.index('Configuration reset complete'))
            self.assertEqual(actions, [('backup', self.stage), ('fallback', fallback), (slot, 'rootfs.ext4'),
                                       (slot, 'boot.img'), ('reset', self.stage), ('trial', slot)])
            self.assertTrue((folder / 'verified.json').exists())

    def test_trial_flag_updates_only_the_qualified_word(self):
        bank = self.stage / 'nvmem'
        initial = bytes(range(24)) + bytes(4) + bytes(range(28, 32))
        bank.write_bytes(initial)
        flag = ram.TrialFlag()
        with patch.dict(ram.BOOT, RTC_FLAG=self.stage / 'missing', read_rtc_flag=lambda: '0x0'), \
                patch.object(flag, 'bank', return_value=bank):
            flag.write_text('bootloader\n')
        self.assertEqual(bank.read_bytes(), initial[:24] + b'\x5f\0\0\0' + initial[28:])

    def test_trial_flag_refuses_pending_or_ambiguous_request(self):
        with patch.dict(ram.BOOT, read_rtc_flag=lambda: '0x5f'):
            with self.assertRaises(ValueError):
                ram.TrialFlag().write_text('bootloader\n')
        with patch.dict(ram.BOOT, RTC_FLAG=self.stage / 'missing', read_rtc_flag=lambda: '0x0',
                        rtc_nvmem_flag=lambda device: '0x0'):
            with self.assertRaises(ValueError):
                ram.TrialFlag().check()


class FirmwareUDISK(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        block = Path(work.name)
        disk = block / 'mmcblk0'
        self.node = Mock()
        self.node.name = 'mmcblk0p14'
        self.node.lstat.return_value.st_mode = stat.S_IFBLK
        self.partition = disk / self.node.name
        self.partition.mkdir(parents=True)
        (block / self.node.name).symlink_to(self.partition)
        (disk / 'dev').write_text('179:0')
        (self.partition / 'partition').write_text('14')
        (self.partition / 'uevent').write_text('DEVTYPE=partition\nPARTNAME=UDISK\n')
        self.stage = Mock()
        self.stage.parent.is_symlink.return_value = False
        self.enterContext(patch.multiple(ram, BLOCK=block, UDISK=self.node, STAGE=self.stage))
        self.mount = self.enterContext(patch.object(ram.subprocess, 'run'))
        self.state = self.enterContext(patch.object(ram.transaction, 'state_directory'))
        self.configure_device(259, 6)

    def configure_device(self, major, minor):
        (self.partition / 'dev').write_text(f'{major}:{minor}\n')
        device = os.makedev(major, minor)
        self.node.lstat.return_value.st_rdev = device
        self.stage.parent.is_mount.side_effect = [False, True]
        self.stage.parent.stat.return_value.st_dev = device
        self.stage.lstat.return_value.st_dev = device

    def test_mount_uses_kernel_assigned_number(self):
        for major, minor in ((259, 6), (179, 14)):
            self.configure_device(major, minor)
            ram.mount_udisk()
            self.mount.assert_called_once_with(['/bin/mount', '-t', 'ext4', '-o', 'rw,nosuid,nodev,noexec',
                                                self.node, self.stage.parent], check=True)
            self.state.assert_called_once_with(self.stage)
            self.mount.reset_mock()
            self.state.reset_mock()

    def test_wrong_partition_identity_stops_before_mount(self):
        for field, value in [('dev', '179:14'), ('partition', '13'), ('uevent', 'PARTNAME=rootfsB'),
                             ('uevent', 'PARTNAME=UDISK\nPARTNAME=other'), ('../dev', '179:8')]:
            path = self.partition / field
            previous = path.read_text()
            path.write_text(value)
            with self.subTest(field=field), self.assertRaises(ValueError):
                ram.mount_udisk()
            path.write_text(previous)
        self.node.lstat.return_value.st_mode = stat.S_IFLNK
        with self.assertRaises(ValueError):
            ram.mount_udisk()
        self.mount.assert_not_called()

    def test_wrong_parent_rejected_even_with_matching_name(self):
        wrong = self.partition.parents[1] / 'mmcblk1' / self.node.name
        wrong.parent.mkdir()
        self.partition.rename(wrong)
        entry = ram.BLOCK / self.node.name
        entry.unlink()
        entry.symlink_to(wrong)
        with self.assertRaises(ValueError):
            ram.mount_udisk()
        self.mount.assert_not_called()

    def test_wrong_mount_or_stage_stops_before_use(self):
        for target in (self.stage.parent.stat, self.stage.lstat):
            self.configure_device(259, 6)
            target.return_value.st_dev = os.makedev(179, 14)
            with self.assertRaises(ValueError):
                ram.mount_udisk()
        self.stage.parent.is_mount.side_effect = [False, False]
        with self.assertRaises(ValueError):
            ram.mount_udisk()
        self.state.assert_not_called()

    def test_verified_mount_logs_even_when_stage_missing(self):
        self.stage.lstat.side_effect = FileNotFoundError
        with patch.object(ram.log, 'start') as start:
            with self.assertRaises(FileNotFoundError):
                ram.mount_udisk(startup=True)
            start.assert_called_once_with(self.stage.parent, startup=True)

    def test_unverified_mount_never_opens_log(self):
        self.stage.parent.stat.return_value.st_dev = 0
        with patch.object(ram.log, 'start') as start:
            with self.assertRaises(ValueError):
                ram.mount_udisk(startup=True)
            start.assert_not_called()


class UpdateLogTests(unittest.TestCase):
    def test_support_log_survives_cleanup_and_excludes_exception_data(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stage = root / '.k2-firmware-update'
            stage.mkdir()
            path = root / 'K2-upgrade.log'
            path.write_text('previous upgrade')
            handoff.start_upgrade_log(root)
            log = ram.UpdateLog()
            log.start(root)
            log.record('Writing boot.img')
            try:
                raise OSError(5, 'secret', 'private.cfg')
            except OSError as error:
                log.failure(error)
            log.close()
            stage.rmdir()
            self.assertEqual(list(root.iterdir()), [path])
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            data = path.read_text()
            self.assertNotIn('previous upgrade', data)
            self.assertIn('Starting firmware upgrade', data)
            self.assertIn('Writing boot.img', data)
            self.assertIn('errno=5', data)
            self.assertNotIn('private.cfg', data)
            self.assertNotIn('secret', data)

    def test_source_and_candidate_milestones_share_log(self):
        with tempfile.TemporaryDirectory() as temp:
            mount = Path(temp)
            handoff.start_upgrade_log(mount)
            handoff.append_upgrade_log('Candidate kernel load passed', mount)
            handoff.append_upgrade_log('Attempting candidate kernel execution', mount)
            log = ram.UpdateLog()
            log.start(mount, startup=True)
            log.record('RAM updater started, UDISK verified; firmware stage available')
            log.close()
            text = (mount / 'K2-upgrade.log').read_text()
            expected = ['Starting firmware upgrade', 'Candidate kernel load passed',
                        'Attempting candidate kernel execution', 'RAM PID1 started',
                        'UDISK identity verified and mounted', 'firmware stage available']
            offsets = [text.index(event) for event in expected]
            self.assertEqual(offsets, sorted(offsets))

    def test_execute_logs_before_freeze_and_after_restore_on_failure(self):
        events = []
        def command(args, **kwargs):
            events.append(args)
            if args[0] == 'kexec':
                raise OSError('failed')
        with patch.object(handoff, 'append_upgrade_log', side_effect=events.append), \
                patch.object(handoff.os, 'sync'), patch.object(handoff.os, 'fork', return_value=1), \
                patch.object(handoff.subprocess, 'run', side_effect=command):
            with self.assertRaises(OSError):
                handoff.execute()
        self.assertIn('Attempting candidate kernel execution', events[0])
        self.assertIn('handoff failed', events[-1])
        self.assertEqual(events[-2], ['/bin/busybox', 'mount', '-o', 'remount,rw', '/mnt/UDISK'])

    def test_unavailable_log_does_not_block_recovery(self):
        log = ram.UpdateLog()
        with tempfile.TemporaryDirectory() as temp:
            log.start(Path(temp) / 'missing')
            log.record('Starting')
            with patch.object(os, 'fsync', side_effect=OSError('full')):
                log.start(Path(temp))
                log.record('Stopping')
            self.assertIsNone(log.stream)

    def test_log_does_not_follow_existing_links(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            protected = root / 'settings'
            protected.write_text('keep')
            protected.chmod(0o600)
            path = root / 'K2-upgrade.log'
            for make in (path.symlink_to, path.hardlink_to):
                make(protected)
                log = ram.UpdateLog()
                log.start(root)
                self.assertIsNone(log.stream)
                handoff.start_upgrade_log(root)
                self.assertFalse(path.is_symlink())
                self.assertEqual(protected.read_text(), 'keep')
                path.unlink()
