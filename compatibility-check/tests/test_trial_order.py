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
        subprocess.run(['cc', '-O2', '-Wall', '-Wextra', '-Werror',
                        f'-DK2_EVIDENCE_ROOT="{self.root}"',
                        str(ROOT / 'runtime/shared-trial/usb-irq-evidence.c'),
                        '-o', str(self.bin / 'k2-usb-irq-evidence')], check=True)
        self.create_video_fixture()
        self.capture_update = ":"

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
        for name in ('k2-root-evidence', 'k2-persist', 'k2-splash', 'k2-wifi-firmware', 'k2-display-evidence', 'k2-pin-evidence', 'k2-usb-irq-evidence'):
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
            --beeper-info) [ "$2" = k2-pro ] && echo physical-beeper-capability=gpio-beeper;;
            --camera-info) echo uvc-capability video0 format=34363248 width=1280 height=720;;
            --chamber-check)
                {self.capture_update}
                echo uvc-capture-summary 30 frames 0 errors 2000 ms
                echo uvc-720p-repeated-capture-passed;;
            --touch-targets)
                [ "$2" = k2-pro ] || exit 1
                echo touch-target-started
                {self.touch_action}
                echo physical-touch-targets-result 5/5
                echo physical-beeper-cues-result 5/5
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
                       'physical-touch-capabilities-read 479 799', 'physical-beeper-capability=gpio-beeper', 'udisk=mounted-read-only',
                       'uvc-capability video0', 'uvc-capture-summary 30 frames 0 errors',
                       '--- kernel log ---', 'Compatibility noninteractive checks completed.',
                       'checkpoint=touch-start'):
            self.assertIn(marker, pre_touch)
        self.assertNotIn('touch-target-started', pre_touch)
        self.assertIn('physical-touch-targets-passed', final)
        self.assertIn('physical-beeper-cues-result 5/5', final)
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

    def test_usb_irq_observation_uses_physical_hosts_and_brackets_existing_capture(self):
        # Reverse the USB bus assignments relative to the conventional numbering.
        for address, bus, exponent in (('4101000', 1, 6), ('4200000', 3, 0)):
            node = self.root / 'proc/device-tree/soc' / ('usb@' + address)
            node.mkdir(parents=True)
            (node / 'compatible').write_bytes(b'allwinner,sun20i-d1-ehci\0generic-ehci\0')
            (node / 'k2,log2-irq-threshold').write_bytes(exponent.to_bytes(4, 'big'))
            self.write(f'sys/bus/platform/devices/{address}.usb/usb{bus}/busnum', str(bus) + '\n')
        (self.root / 'proc/device-tree/soc/usb@4101000/k2,chamber-camera').touch()
        self.write('sys/module/ehci_hcd/parameters/log2_irq_thresh', '3\n')
        self.stub('dmesg', 'printf "%s\\n" "ehci-platform 4101000.usb: IRQ threshold 64 microframes (8000 us)" '
                           '"ehci-platform 4200000.usb: IRQ threshold 1 microframes (125 us)"')
        self.write('proc/interrupts', ' CPU0 CPU1\n242: 100 50 GIC 62 Level ehci_hcd:usb1\n243: 40 10 GIC 65 Level ehci_hcd:usb3\n')
        self.capture_update = (f"printf '3.72 0\\n' > '{self.proc}/uptime'; "
                               f"printf ' CPU0 CPU1\\n242: 300 100 GIC 62 Level ehci_hcd:usb1\\n243: 60 20 GIC 65 Level ehci_hcd:usb3\\n' > '{self.proc}/interrupts'")
        result = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        final = (self.record / '2').read_text()
        for expected in ('usb-irq-fallback=3',
                         'usb-irq-config host=4101000.usb marker=present dt=6 bus=1',
                         'usb-irq-config host=4200000.usb marker=absent dt=0 bus=3',
                         'usb-irq-sample stage=begin host=4101000.usb bus=1 irq=242 uptime=1.72 total=150',
                         'usb-irq-sample stage=end host=4101000.usb bus=1 irq=242 uptime=3.72 total=400',
                         'usb-irq-sample stage=begin host=4200000.usb bus=3 irq=243 uptime=1.72 total=50',
                         'usb-irq-sample stage=end host=4200000.usb bus=3 irq=243 uptime=3.72 total=80'):
            self.assertIn(expected, final)
        self.assertLess(final.index('usb-irq-sample stage=begin'), final.index('usb-irq-sample stage=end'))
        self.assertIn('uvc-capture-summary 30 frames 0 errors', final)

    def test_usb_irq_invalid_configuration_and_shared_counter_remain_unverified(self):
        node = self.root / 'proc/device-tree/soc/usb@4101000'
        node.mkdir(parents=True)
        (node / 'compatible').write_bytes(b'generic-ehci\0')
        (node / 'k2,log2-irq-threshold').write_bytes(b'\x00\x00\x00\x07')
        self.write('sys/bus/platform/devices/4101000.usb/usb1/busnum', '1\n')
        self.write('proc/interrupts', ' CPU0 CPU1\n242: 100 50 GIC 62 Level other, ehci_hcd:usb1\n')
        result = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        final = (self.record / '2').read_text()
        self.assertIn('usb-irq-config host=4101000.usb marker=absent dt=invalid bus=1', final)
        self.assertNotIn('usb-irq-sample', final)
        self.assertIn('uvc-capture-summary 30 frames 0 errors', final)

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
