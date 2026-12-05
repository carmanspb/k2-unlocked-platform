# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise init retry/backfill behavior with unavailable storage and no real mounts."""
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]


class StartupLogging(unittest.TestCase):
    def prepare_fixture_tree(self, root, inventory, console_available, identity_match, interface_up):
        for name in ('bin', 'dev', 'proc', 'sys', 'persist'):
            (root / name).mkdir()
        if inventory:
            fields = {
                'devices/system/cpu/online': '0-1\n',
                'devices/system/clocksource/clocksource0/current_clocksource': 'arch_sys_counter\n',
                'bus/sdio/devices/mmc1:0001:2/vendor': '0x02d0\n',
                'bus/sdio/devices/mmc1:0001:2/device': '0xa9bf\n',
                'bus/sdio/devices/mmc1:0001:2/class': '0x00\n',
                'bus/sdio/devices/mmc1:0001:2/serial': 'fixture-private-identity\n',
                'bus/sdio/devices/mmc1:0001:2/uevent': 'fixture-private-identity\n',
                'devices/platform/usb/usb_host': 'fixture-role-action\n',
                'bus/i2c/devices/i2c-3/name': 'mv64xxx_i2c adapter\n',
                'bus/i2c/devices/3-0014/name': 'gt911\n',
                'bus/i2c/devices/3-0014/uevent': 'fixture-private-identity\n',
            }
            for name, value in fields.items():
                p = root / 'sys' / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(value)
            driver = root / 'sys/bus/sdio/drivers/brcmfmac'
            driver.mkdir(parents=True)
            (driver / 'mmc1:0001:2').symlink_to(root / 'sys/bus/sdio/devices/mmc1:0001:2')
            (driver / 'module').symlink_to(root / 'sys/devices')
        if console_available:
            (root / 'dev/console').touch()
        else:
            # A failed console open must not prevent USB/RAM diagnostics.
            (root / 'dev/console').mkdir()
        if identity_match is not None:
            (root / 'wireless.expected-mac').write_text('02:00:00:00:00:01\n')
            address = root / 'sys/class/net/wlan0/address'
            address.parent.mkdir(parents=True, exist_ok=True)
            address.write_text('02:00:00:00:00:01\n' if identity_match else '02:00:00:00:00:02\n')
            (address.parent / 'flags').write_text('0x1003\n' if interface_up else '0x1002\n')

    def install_fixture_mocks(self, root, usb_hangs, slot_log):
        mocks = {
            'usb': '#!/bin/sh\necho fixture-usb-setup-before-storage\nexit 1\n',
            'mount': '#!/bin/sh\nexit 0\n',
            'httpd': '#!/bin/sh\nexit 0\n',
            'dmesg': '#!/bin/sh\necho fixture-kernel-message\n',
            'uname': '#!/bin/sh\necho fixture-kernel-release\n',
            'sleep': '#!/usr/bin/env python3\nimport sys,time\nif sys.argv[1] != "1": time.sleep(60)\n',
            'k2-persist': '''#!/usr/bin/env python3
import os,sys
from pathlib import Path
root=Path(os.environ['FIXTURE'])
mode=sys.argv[1]
if mode=='prepare':
 p=root/'attempts';n=int(p.read_text())+1 if p.exists() else 1;p.write_text(str(n))
 if n<=int(os.environ['FAILURES']):
  print('fixture-storage-not-yet-visible',file=sys.stderr);sys.exit(1)
 run=root/'persist/k2-unlocked-diagnostics/boot-01';run.mkdir(parents=True)
 print(run)
elif mode in ('note','startup'):
 p=Path(sys.argv[2])/('progress.log' if mode=='note' else 'startup.log')
 data=sys.stdin.buffer.read()
 old=p.read_bytes() if p.exists() else b''
 p.write_bytes(old+data if mode=='note' else old+data[len(old):])
elif mode=='follow':
 import time
 time.sleep(60)
''',
        }
        if usb_hangs:
            mocks['usb'] = '#!/bin/sh\necho fixture-usb-setup-before-storage\nexec /bin/sleep 60\n'
        if slot_log:
            mocks['k2-slotlog'] = '''#!/usr/bin/env python3
import os,sys
from pathlib import Path
root=Path(os.environ['FIXTURE'])
(root/'slot-snapshot').write_bytes(sys.stdin.buffer.read())
print('fixture-slot-snapshot-written')
'''
        for name, source in mocks.items():
            path = root / 'bin' / name
            path.write_text(source)
            path.chmod(0o755)

    def prepare_init_script(self, root, usb_hangs):
        source = (ROOT / 'compatibility-check/runtime/diagnostic/init').read_text()
        # Redirect filesystem paths and command discovery, leaving init's control flow intact.
        source = re.sub(r'/(?:run|dev|proc|sys|persist)(?=/|\b)',
                        lambda match: str(root) + match[0], source)
        source = source.replace('/usb;', f'{root}/bin/usb;')
        if usb_hangs:
            source = source.replace('timeout -k 2 15', 'timeout -k 1 0.1')
        source = source.replace('/bin/k2-slotlog', shlex.quote(str(root / 'bin/k2-slotlog')))
        source = source.replace('/startup.log', str(root / 'startup.log'))
        source = source.replace('/wireless.expected-mac', str(root / 'wireless.expected-mac'))
        source = source.replace('/bin/iw', str(root / 'bin/iw'))
        source = source.replace('/wireless-regulatory', str(root / 'wireless-regulatory'))
        source = source.replace('export PATH=/bin', f'export PATH={root}/bin:{os.defpath}')
        script = root / 'init'
        script.write_text(source)
        return script

    def await_fixture_startup(self, root, process, failures, identity_match):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            report = root / 'run/report/progress.log'
            identity_done = identity_match is None or ((root / 'startup.log').exists() and
                            'wireless-interface-' in (root / 'startup.log').read_text())
            if report.exists() and 'diagnostic-startup-complete' in report.read_text() and identity_done:
                durable = root / 'persist/k2-unlocked-diagnostics/boot-01/startup.log'
                if failures >= 5 or (durable.exists() and 'diagnostic-startup-complete' in durable.read_text()):
                    break
            if process.poll() is not None:
                self.fail('Init exited before completing fixture startup')
            time.sleep(0.05)
        else:
            self.fail('Fixture startup timed out')
        return report

    def assert_storage_startup(self, root, failures, slot_log, report):
        ram = (root / 'startup.log').read_text()
        self.assertEqual((root / 'startup.log').stat().st_mode & 0o777, 0o600)
        self.assertIn('fixture-storage-not-yet-visible', ram)
        self.assertIn('kernel-release-fixture-kernel-release', ram)
        self.assertLess(ram.index('kernel-release-fixture-kernel-release'),
                        ram.index('fixture-usb-setup-before-storage'))
        self.assertLess(ram.index('fixture-usb-setup-before-storage'), ram.index('storage-prepare-attempt-1'))
        if slot_log:
            snapshot = (root / 'slot-snapshot').read_text()
            self.assertIn('kernel-release-fixture-kernel-release', snapshot)
            self.assertIn('fixture-kernel-message', snapshot)
            self.assertNotIn('fixture-usb-setup-before-storage', snapshot)
            self.assertLess(ram.index('fixture-slot-snapshot-written'), ram.index('fixture-usb-setup-before-storage'))
            self.assertNotIn('storage-prepare-attempt', snapshot)
            self.assertLess(ram.index('fixture-slot-snapshot-written'), ram.index('storage-prepare-attempt-1'))
            self.assertEqual((root / 'run/private/slotlog-snapshot.log').stat().st_mode & 0o777, 0o600)
        if failures < 5:
            durable = (root / 'persist/k2-unlocked-diagnostics/boot-01/startup.log').read_text()
            self.assertIn('storage-prepare-failed-1', durable)
            self.assertIn('storage-prepare-failed-2', durable)
            self.assertIn('fixture-storage-not-yet-visible', durable)
            self.assertIn('diagnostic-startup-complete', durable)
            self.assertEqual(durable.count('diagnostic-init-entered'), 1)
        else:
            self.assertIn('persistent-logging-unavailable', ram)
            self.assertFalse((root / 'persist/k2-unlocked-diagnostics').exists())
        self.assertNotIn('fixture-storage-not-yet-visible', report.read_text())
        return ram

    def assert_identity_inventory(self, root, ram, report, identity_match, interface_up, inventory):
        if identity_match is not None:
            result = 'match' if identity_match else 'mismatch'
            self.assertIn('wireless-stock-identity-' + result, ram)
            self.assertNotIn('02:00:00:00:00:', ram)
            self.assertNotIn('02:00:00:00:00:', report.read_text())
            self.assertEqual((root / 'sys/class/net/wlan0/address').read_text(),
                             '02:00:00:00:00:01\n' if identity_match else '02:00:00:00:00:02\n')
            self.assertIn('wireless-interface-unexpectedly-up' if interface_up else 'wireless-interface-down', ram)
            self.assertEqual((root / 'sys/class/net/wlan0/flags').read_text(),
                             '0x1003\n' if interface_up else '0x1002\n')
        if inventory:
            # This RAM log is the USB stream's input even when storage fails.
            section = ram.split('--- inventory ---\n', 1)[1].split('--- inventory end ---', 1)[0]
            for value in ('sdio brcmfmac: mmc1:0001:2', '0-1', 'arch_sys_counter',
                          'vendor 0x02d0', 'device 0xa9bf', 'class 0x00',
                          'i2c-3 mv64xxx_i2c adapter', '3-0014 gt911', 'touch-client-driver-unbound'):
                self.assertIn(value, section)
            self.assertNotIn('brcmfmac: module', section)
            for secret in ('fixture-private-identity', 'fixture-role-action'):
                self.assertNotIn(secret, ram)
                self.assertNotIn(secret, (root / 'run/report/inventory.txt').read_text())

    def exercise(self, failures, console_available=True, slot_log=False, inventory=False, identity_match=None, interface_up=False, usb_hangs=False):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.prepare_fixture_tree(root, inventory, console_available, identity_match, interface_up)
            self.install_fixture_mocks(root, usb_hangs, slot_log)
            script = self.prepare_init_script(root, usb_hangs)
            env = dict(os.environ, FIXTURE=str(root), FAILURES=str(failures))
            process = subprocess.Popen(['/bin/sh', str(script)], env=env, start_new_session=True,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                report = self.await_fixture_startup(root, process, failures, identity_match)
                ram = self.assert_storage_startup(root, failures, slot_log, report)
                self.assert_identity_inventory(root, ram, report, identity_match, interface_up, inventory)
            finally:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=5)

    def test_delayed_storage_errors_are_backfilled_privately(self):
        self.exercise(2)

    def test_unavailable_storage_keeps_errors_in_ram_and_completes_startup(self):
        self.exercise(5)

    def test_failed_console_open_does_not_stop_diagnostics(self):
        self.exercise(5, console_available=False)

    def test_slot_snapshot_precedes_storage_protection_and_stays_private(self):
        self.exercise(5, slot_log=True)

    def test_inventory_reaches_USB_input_without_storage_or_identity_attributes(self):
        self.exercise(5, inventory=True)

    def test_private_wireless_identity_match_is_reported_without_address(self):
        self.exercise(5, identity_match=True)

    def test_private_wireless_identity_mismatch_is_reported_without_changing_it(self):
        self.exercise(5, identity_match=False)

    def test_unexpected_wireless_link_state_is_reported_without_changing_it(self):
        self.exercise(5, identity_match=True, interface_up=True)

    def test_early_checkpoint_survives_blocked_usb_setup(self):
        self.exercise(2, slot_log=True, usb_hangs=True)
