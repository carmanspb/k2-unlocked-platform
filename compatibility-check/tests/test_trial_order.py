# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Run the shared trial entrypoint with isolated device and command fixtures."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class TrialOrder(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.run = self.root / 'run'
        self.run.mkdir()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.proc = self.root / 'proc'
        self.proc.mkdir()
        self.sys = self.root / 'sys'
        self.sys.mkdir()
        self.release = '6.18.66-k2unlocked-0.1.0'
        self.record = self.root / 'records'
        self.record.mkdir()
        self.write('proc/cmdline', 'k2_compatibility=1 k2_compat_model=k2-pro root=/dev/mmcblk0p7 rootfstype=squashfs init=/sbin/init rdinit=/init\n')
        self.write('proc/uptime', '1.72 0\n')
        self.write('proc/mounts', 'root / squashfs ro 0 0\n')
        self.write('proc/self/mounts', 'sys /sys sysfs ro 0 0\n')
        self.write('proc/meminfo', 'MemTotal: 128000 kB\n')
        self.write('proc/interrupts', '')
        self.write('etc/kernel-release', self.release + '\n')
        self.write('proc/device-tree/compatible', 'creality,k2pro\0')
        self.write('sys/devices/system/cpu/online', '0-1\n')
        self.write('sys/module/firmware_class/parameters/path', '\n')
        self.write('sys/class/input/event0/device/properties', '2\n')
        self.write('sys/class/input/event0/device/capabilities/ev', 'b\n')
        self.write('sys/class/input/event0/device/capabilities/abs', '2608000 3\n')
        self.stub('mount', 'exit 0')
        self.stub('reboot', 'echo rebooted')
        self.stub('uname', f'echo {self.release}')
        self.stub('dmesg', 'echo "k2-panel-enabled=st7701_9bit_mipi_tjc_480_800"')
        self.stub('k2-root-evidence', f'cat > "{self.record}/$1"')
        self.stub('k2-persist', 'echo udisk=mounted-read-only')
        self.stub('k2-wifi-firmware', '[ "$1" != probe ] || echo wifi-check=registered-down')
        self.stub('k2-display-evidence', 'echo display-device=fb0')
        self.stub('k2-pin-evidence', 'echo dt-gpio-panel-reset=PE13')
        self.create_video_fixture()

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
        return path

    def stub(self, name, script):
        path = self.write('bin/' + name, '#!/bin/sh\n' + script + '\n')
        path.chmod(0o755)

    def create_video_fixture(self):
        usb = self.sys / 'devices/platform/4101000.usb/usb1/1-1'
        interface = usb / '1-1:1.0'
        interface.mkdir(parents=True)
        for name, value in {'devpath': '1', 'speed': '480', 'idVendor': '1d6c',
                            'idProduct': '0103', 'bcdDevice': '0200'}.items():
            (usb / name).write_text(value + '\n')
        video = self.sys / 'class/video4linux/video0'
        video.mkdir(parents=True)
        (video / 'device').symlink_to(interface)
        (video / 'index').write_text('0\n')
        (video / 'k2_camera_modes').write_text('h264-720p15\n')

    def script(self):
        data = (ROOT / 'runtime/shared-trial/init').read_text()
        data = data.replace('export PATH=/bin', f'export PATH="{self.bin}:/usr/bin:/bin"\nexport INIT_PID=$$')
        # Preserve actual control flow; only substitute hardware and commands.
        for name in ('/run/', '/proc/', '/sys/', '/etc/kernel-release'):
            data = data.replace(name, str(self.root) + name)
        for name in ('k2-root-evidence', 'k2-persist', 'k2-splash', 'k2-wifi-firmware', 'k2-display-evidence', 'k2-pin-evidence'):
            data = data.replace('/bin/' + name, str(self.bin / name))
        data = data.replace('/dev/fb0', '/dev/null')
        # Keep the real bounded-wait logic, but accelerate fixture time.
        data = data.replace('sleep 1', 'sleep 0.02')
        data = data.replace('reboot -f\n', 'reboot -f; trap - EXIT; exit 0\n')
        data = data.replace("grep -Eq '^[^ ]+ /sys sysfs '", f"grep -Eq '^[^ ]+ {self.sys} sysfs '")
        return data

    def splash(self, mode):
        self.stub('k2-splash', f'''case "$1" in
            --splash) {mode};;
            --touch-info) echo physical-touch-capabilities-read 479 799;;
            --camera-info) echo uvc-capability video0 format=34363248 width=1280 height=720;;
            --chamber-check)
                echo uvc-capture-summary 30 frames 0 errors 2000 ms
                echo uvc-720p-repeated-capture-passed;;
            --touch-targets)
                echo touch-target-started
                {self.touch_action}
                echo physical-touch-targets-result 5/5
                echo physical-touch-targets-passed;;
        esac''')

    def execute(self, splash='echo splash-readback-passed', touch=':'):
        self.touch_action = touch
        self.splash(splash)
        return subprocess.run(['/bin/sh', '-c', self.script()], capture_output=True, text=True, timeout=20)

    def latest(self):
        records = [path.read_text() for path in self.record.iterdir() if path.name != '2']
        return max(records, key=lambda data: int(data.rsplit('checkpoint-sequence=', 1)[1].splitlines()[0]))

    def test_early_kernel_excerpt_survives_first_splash_interruption(self):
        self.stub('dmesg', 'printf "%s\\n" "k2-panel-enabled=st7701_9bit_mipi_tjc_480_800" '
                           '"kernel command line: PRIVATE" "serial number PRIVATE"')
        self.touch_action = ':'
        self.splash('echo splash-readback-passed')
        # Kill the actual trial shell as its first drawing operation begins.
        self.stub('k2-splash', 'kill -9 "$INIT_PID"; exit 0')
        result = subprocess.run(['/bin/sh', '-c', self.script()], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, -9)
        early = self.latest()
        self.assertIn('checkpoint=ram-workspace', early)
        self.assertIn('--- early kernel log ---', early)
        self.assertIn('k2-panel-enabled=st7701_9bit_mipi_tjc_480_800', early)
        self.assertNotIn('PRIVATE', early)

    def test_automatic_results_are_saved_before_physical_touch(self):
        result = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        final = (self.record / '2').read_text()
        automatic = [path.read_text() for path in self.record.iterdir()
                     if path.name != '2' and 'touch-target-started' not in path.read_text()]
        pre_touch = max(automatic, key=lambda data: int(data.rsplit('checkpoint-sequence=', 1)[1].splitlines()[0]))
        for marker in ('display-device=fb0', 'dt-gpio-panel-reset=PE13', 'wifi-check=registered-down', 'touchscreen=found',
                       'physical-touch-capabilities-read 479 799', 'udisk=mounted-read-only',
                       'uvc-capability video0', 'uvc-capture-summary 30 frames 0 errors',
                       '--- kernel log ---', 'Compatibility noninteractive checks completed.',
                       'checkpoint=touch-start'):
            self.assertIn(marker, pre_touch)
        self.assertNotIn('touch-target-started', pre_touch)
        self.assertIn('physical-touch-targets-passed', final)
        self.assertIn('Compatibility startup checks completed.', final)
        self.assertIn('rebooted', result.stdout)

    def test_black_screen_continues_other_checks_and_skips_touch(self):
        self.stub('k2-display-evidence', 'echo display-device=fb0; exit 1')
        result = self.execute(splash='echo splash-error=framebuffer-query; exit 1')
        self.assertEqual(result.returncode, 0, result.stderr)
        final = (self.record / '2').read_text()
        for marker in ('splash-error=framebuffer-query', 'display-state=unavailable',
                       'wifi-check=registered-down', 'udisk=mounted-read-only',
                       'uvc-capture-summary 30 frames 0 errors', 'touch-target-skipped=display-unavailable'):
            self.assertIn(marker, final)
        self.assertNotIn('touch-target-started', final)
        self.assertIn('rebooted', result.stdout)

    def test_unresponsive_splash_is_bounded_without_stopping_probes(self):
        result = self.execute(splash='sleep 60')
        self.assertEqual(result.returncode, 0, result.stderr)
        final = (self.record / '2').read_text()
        self.assertIn('splash-stage-result=display exit=124', final)
        self.assertIn('wifi-check=registered-down', final)
        self.assertIn('udisk=mounted-read-only', final)
        self.assertIn('uvc-capture-summary 30 frames 0 errors', final)
        self.assertIn('touch-target-skipped=display-unavailable', final)
        self.assertIn('rebooted', result.stdout)

    def test_missing_storage_and_camera_are_recorded_before_touch(self):
        self.stub('k2-persist', 'echo "expected exactly one UDISK partition" >&2; exit 1')
        (self.sys / 'class/video4linux/video0/k2_camera_modes').unlink()
        result = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        final = (self.record / '2').read_text()
        for marker in ('udisk-probe-exit=1', 'udisk-probe-reason=partition-missing-or-ambiguous',
                       'camera-capture=not-enumerated', 'chamber-check-unavailable',
                       'wifi-check=registered-down', 'physical-touch-targets-passed'):
            self.assertIn(marker, final)

    def test_interruption_during_touch_keeps_complete_automatic_evidence(self):
        result = self.execute(touch='kill -9 "$INIT_PID"; exit 0')
        self.assertEqual(result.returncode, -9)
        self.assertFalse((self.record / '2').exists())
        pre_touch = self.latest()
        self.assertIn('Compatibility noninteractive checks completed.', pre_touch)
        self.assertIn('checkpoint=touch-start', pre_touch)
        self.assertIn('wifi-check=registered-down', pre_touch)
        self.assertNotIn('touch-target-started', pre_touch)
