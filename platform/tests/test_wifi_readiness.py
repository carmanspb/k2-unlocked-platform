"""Exercise the installed Wi-Fi readiness hook without accessing a network."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('wifi_linux_layout', ROOT / 'platform/build/support/linux_layout.py')
layout = importlib.util.module_from_spec(spec)
spec.loader.exec_module(layout)


class WiFiReadiness(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        layout.configure_wifi_readiness(self.root)
        self.hook = self.root / 'etc/network/if-pre-up.d/k2-wifi-ready'
        self.assertEqual(self.hook.stat().st_mode & 0o777, 0o755)
        self.clock = self.root / 'uptime'
        self.clock.write_text('100.0 0\n')
        self.events = self.root / 'events'
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.cli = self.bin / 'wpa_cli'
        self.cli.write_text('#!' + sys.executable + '\n' + '''
import os,time
from pathlib import Path
p=Path(os.environ['EVENTS'])
with p.open('a') as f: f.write('association '+os.environ['IFACE']+'\\n')
n=sum(line.startswith('association ') for line in p.read_text().splitlines())
if os.environ['SCENARIO']=='hang': time.sleep(10)
if os.environ['SCENARIO']=='unavailable': raise SystemExit(1)
state='COMPLETED' if n>=int(os.environ['READY_AFTER']) else 'SCANNING'
if os.environ['SCENARIO']=='false-completed': state='DISCONNECTED\\nnote=wpa_state=COMPLETED'
print('wpa_state='+state)
''')
        self.cli.chmod(0o755)
        sleep = self.bin / 'sleep'
        sleep.write_text('#!/bin/sh\nread -r up unused < "$CLOCK"\n'
                         'printf "%s.0 0\\n" "$(( ${up%%.*} + $1 ))" > "$CLOCK"\n')
        sleep.chmod(0o755)
        busybox = shutil.which('busybox')
        if not busybox:
            self.skipTest('busybox is required by Platform host tests')
        script = self.hook.read_text().replace('/bin/busybox', busybox)
        self.hook.write_text(script.replace('/sbin/wpa_cli', str(self.cli)).replace('/proc/uptime', str(self.clock)))

    def run_hook(self, *, iface='wlan0', wifi=True, scenario='normal', ready_after=1, phase='pre-up'):
        env = dict(os.environ, PATH=str(self.bin)+os.pathsep+os.environ['PATH'], IFACE=iface,
                   IF_WIFI_CONFIG_PATH='/run/k2-unlocked/wpa_supplicant.conf' if wifi else '',
                   IF_WIFI_PSK='', PHASE=phase, EVENTS=str(self.events), CLOCK=str(self.clock),
                   SCENARIO=scenario, READY_AFTER=str(ready_after))
        result = subprocess.run(['sh', str(self.hook)], env=env, capture_output=True, text=True, timeout=4)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def events_read(self):
        return self.events.read_text().splitlines() if self.events.exists() else []

    def complete_dhcp(self, iface):
        # Model the next ifupdown phase; it can only run after pre-up returns.
        with self.events.open('a') as f:
            f.write('dhcp '+iface+'\n')

    def test_wifi_waits_for_association_before_dhcp(self):
        result = self.run_hook(ready_after=3)
        self.complete_dhcp('wlan0')
        self.assertEqual(self.events_read(), ['association wlan0']*3+['dhcp wlan0'])
        self.assertEqual(result.stdout, '')

    def test_already_connected_wifi_has_no_sleep(self):
        self.run_hook()
        self.assertEqual(self.clock.read_text(), '100.0 0\n')
        self.assertEqual(self.events_read(), ['association wlan0'])

    def test_ethernet_only_dhcp_does_not_wait_for_wifi(self):
        self.run_hook(iface='eth0', wifi=False)
        self.complete_dhcp('eth0')
        self.assertEqual(self.events_read(), ['dhcp eth0'])
        self.assertEqual(self.clock.read_text(), '100.0 0\n')

    def test_wifi_only_does_not_require_an_ethernet_device(self):
        self.run_hook(ready_after=2)
        self.complete_dhcp('wlan0')
        self.assertEqual(self.events_read(), ['association wlan0']*2+['dhcp wlan0'])

    def test_both_interfaces_keep_separate_readiness(self):
        self.run_hook(iface='eth0', wifi=False)
        self.complete_dhcp('eth0')
        self.run_hook(ready_after=3)
        self.complete_dhcp('wlan0')
        self.assertEqual(self.events_read(), ['dhcp eth0']+['association wlan0']*3+['dhcp wlan0'])

    def test_missing_access_point_continues_after_bounded_wait(self):
        result = self.run_hook(ready_after=100)
        self.complete_dhcp('wlan0')
        self.assertEqual(self.clock.read_text(), '130.0 0\n')
        self.assertEqual(self.events_read()[-1], 'dhcp wlan0')
        self.assertIn('background DHCP retries', result.stdout)

    def test_unavailable_control_socket_keeps_dhcp_retry_path(self):
        result = self.run_hook(scenario='unavailable')
        self.assertIn('background DHCP retries', result.stdout)
        self.assertEqual(self.clock.read_text(), '130.0 0\n')

    def test_hung_status_command_is_bounded(self):
        self.hook.write_text(self.hook.read_text().replace('+ 30', '+ 1'))
        started = time.monotonic()
        result = self.run_hook(scenario='hang')
        self.assertLess(time.monotonic()-started, 3)
        self.assertIn('background DHCP retries', result.stdout)

    def test_partial_completed_text_does_not_pass(self):
        result = self.run_hook(scenario='false-completed')
        self.assertIn('background DHCP retries', result.stdout)

    def test_disabled_wifi_and_other_phases_do_not_query_supplicant(self):
        self.run_hook(wifi=False)
        self.run_hook(phase='post-down')
        self.assertEqual(self.events_read(), [])
