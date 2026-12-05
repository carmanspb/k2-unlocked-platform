# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise startup refusal paths with inert commands and synthetic inputs."""
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class NetworkGuards(unittest.TestCase):
    def prepare_network_commands(self):
        for name, body in {
            'uname': 'echo 6.18.66-k2-unlocked-minimal', 'id': 'echo 0',
            'stat': 'printf "0:"; /usr/bin/stat -c %a "$3"',
            'modprobe': 'echo "module $*" >>"$CALLS"; exit "${MODULE_EXIT:-0}"',
            'iw': 'echo regulatory >>"$CALLS"; printf "global\\ncountry DE: DFS-ETSI\\n"',
            'iw-link': 'echo "Not connected."',
            'iw-list': 'echo "Wiphy phy0"',
            'sleep': ':',
            'ifconfig': 'echo "interface $*" >>"$CALLS"',
            'ip': 'echo LINK >>"$CALLS"; exit "${LINK_EXIT:-1}"',
            'wpa_supplicant': 'echo ASSOCIATION >>"$CALLS"; exit 1',
        }.items():
            p = self.bin / name
            p.write_text('#!/bin/sh\n' + body + '\n')
            p.chmod(0o700)
        source = (ROOT / 'compatibility-check/runtime/minimal-linux/network').read_text()
        source = source.replace('export PATH=/usr/sbin:/usr/bin:/sbin:/bin',
                                'export PATH=' + str(self.bin) + ':/usr/bin:/bin')
        source = re.sub(r'/etc/k2-unlocked/private|/run/private|/run/log|/sys/class/net|/sys/module|/usr/sbin/k2-minimal-init',
                        lambda match: str(self.root) + match.group(), source)
        source = source.replace('iw dev wlan0 link', 'iw-link').replace('iw list', 'iw-list')
        self.script = self.root / 'network'
        self.script.write_text(source)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.calls = self.root / 'calls'
        self.profile = self.root / 'etc/k2-unlocked/private'
        self.profile.mkdir(parents=True, mode=0o700)
        for name, value in {
            'network-profile': 'k2-minimal-private-v2\n', 'country': 'US\n',
            'expected_mac': '02:00:00:00:00:01\n',
            'wpa_supplicant.conf': 'country=US\n# SYNTHETIC-SECRET\n',
            'ssh_password_hash': '$6$synthetic$' + 'A' * 86 + '\n', 'ssh_host_ed25519_key': 'synthetic\n',
        }.items():
            p = self.profile / name
            p.write_text(value)
            p.chmod(0o600)
        for folder in ('run/private', 'run/log', 'sys/class/net/wlan0'):
            (self.root / folder).mkdir(parents=True)
        parameter = self.root / 'sys/module/brcmfmac/parameters/ignore_country_ie'
        parameter.parent.mkdir(parents=True)
        parameter.write_text('Y\n')
        (self.root / 'run/private/storage-ready').write_text('protected\n')
        (self.root / 'run/private/return-worker.pid').write_text(str(os.getpid()))
        (self.root / 'sys/class/net/wlan0/address').write_text('02:00:00:00:00:01\n')
        device = self.root / 'sys/class/net/wlan0/device'
        device.mkdir()
        (device / 'modalias').write_text('sdio:c00v02D0dA9BF\n')
        driver = self.root / 'sys/bus/sdio/drivers/brcmfmac'
        driver.mkdir(parents=True)
        (device / 'driver').symlink_to(driver, target_is_directory=True)
        self.prepare_network_commands()

    def association_fixture(self, dhcp_ok=True):
        pidfile = self.root / 'supplicant.pid'
        shims = {
            'iw': 'echo regulatory >>"$CALLS"; printf "global\\ncountry US: DFS-FCC\\n"',
            'wpa_supplicant': 'echo $$ >"' + str(pidfile) + '"; exec /bin/sleep 30',
            'wpa_cli': 'echo wpa_state=COMPLETED',
            'udhcpc': ('echo qualified >"' + str(self.root / 'run/private/dhcp-ready') + '"') if dhcp_ok else 'exit 1',
        }
        for name, body in shims.items():
            (self.bin / name).write_text('#!/bin/sh\n' + body + '\n')
            (self.bin / name).chmod(0o700)
        init = self.root / 'usr/sbin/k2-minimal-init'
        init.parent.mkdir(parents=True)
        init.write_text('#!/bin/sh\necho SSH >>"$CALLS"\n')
        init.chmod(0o700)
        def cleanup():
            if pidfile.exists():
                try:
                    os.kill(int(pidfile.read_text()), signal.SIGTERM)
                except ProcessLookupError:
                    pass
        self.addCleanup(cleanup)

    def test_success_starts_ssh_only_after_association_and_dhcp(self):
        self.association_fixture()
        result = subprocess.run(['sh', str(self.script)], env=dict(os.environ, CALLS=str(self.calls)),
                                capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        log = (self.root / 'run/log/startup.log').read_text()
        stages = ['identity', 'regulatory', 'association', 'dhcp', 'network']
        expected = ['minimal-linux-' + stage + '-qualified' for stage in stages]
        expected.insert(-1, 'minimal-linux-regulatory-retained')
        expected[:0] = ['minimal-linux-association-cleared', 'minimal-linux-host-authentication-qualified']
        self.assertEqual(log.splitlines(), expected)
        self.assertIn('module brcmfmac feature_disable=0x2000 ignore_country_ie=0', self.calls.read_text())
        self.assertIn('SSH', self.calls.read_text())
        self.assertEqual((self.root / 'run/private/network-ready').read_text(), 'qualified\n')
        self.assertNotIn('SYNTHETIC-SECRET', log + result.stderr.decode() + result.stdout.decode())

    def test_existing_radio_association_stops_before_authentication(self):
        self.association_fixture()
        (self.bin / 'iw-link').write_text('#!/bin/sh\necho "Connected to SYNTHETIC-SECRET"\n')
        log = self.run_network()
        self.assertIn('failed-association-clear', log)
        self.assertIn('interface wlan0 down', self.calls.read_text())
        self.assertNotIn('interface wlan0 up', self.calls.read_text())
        self.assertNotIn('SSH', self.calls.read_text())
        self.assertFalse((self.root / 'run/private/link-state').exists())

    def test_firmware_handshake_capability_stops_before_association(self):
        self.association_fixture()
        (self.bin / 'iw-list').write_text('#!/bin/sh\nprintf "Wiphy phy0\\n  [4WAY_HANDSHAKE_STA_PSK]\\n"\n')
        log = self.run_network()
        self.assertIn('failed-host-authentication', log)
        self.assertNotIn('interface wlan0 up', self.calls.read_text())
        self.assertNotIn('SSH', self.calls.read_text())

    def test_unavailable_radio_capabilities_stop_before_association(self):
        self.association_fixture()
        (self.bin / 'iw-list').write_text('#!/bin/sh\nexit 1\n')
        self.assertIn('failed-host-authentication', self.run_network())
        self.assertNotIn('interface wlan0 up', self.calls.read_text())

    def test_failed_dhcp_never_starts_ssh_or_marks_network_ready(self):
        self.association_fixture(dhcp_ok=False)
        self.assertIn('failed-dhcp', self.run_network())
        self.assertNotIn('SSH', self.calls.read_text())
        self.assertFalse((self.root / 'run/private/network-ready').exists())
        self.assertFalse((self.root / 'run/private/wpa.conf').exists())

    def test_association_failure_retains_only_fixed_diagnostics(self):
        self.association_fixture()
        daemon = self.bin / 'wpa_supplicant'
        logpath = self.root / 'run/private/supplicant.log'
        daemon.write_text('#!/bin/sh\necho $$ >"' + str(self.root / 'supplicant.pid') +
                          '"\nprintf "%s\\n" '
                          "'CTRL-EVENT-ASSOC-REJECT bssid=02:00:00:00:00:01 SSID=SYNTHETIC-SECRET' "
                          "'CTRL-EVENT-SSID-TEMP-DISABLED reason=WRONG_KEY SSID=SYNTHETIC-SECRET' "
                          "'unrecognized SYNTHETIC-SECRET' >\"" + str(logpath) +
                          '\"\nexec /bin/sleep 30\n')
        (self.bin / 'wpa_cli').write_text('#!/bin/sh\nprintf "%s\\n" '
                                        "'ssid=SYNTHETIC-SECRET' 'wpa_state=SCANNING'\n")
        (self.bin / 'sleep').write_text('#!/bin/sh\n/bin/sleep .01\n')
        log = self.run_network()
        self.assertIn('minimal-linux-association-detail-association-rejected', log)
        self.assertIn('minimal-linux-association-detail-incorrect-key', log)
        self.assertIn('minimal-linux-association-state-SCANNING', log)
        self.assertNotIn('02:00:00:00:00:01', log)
        self.assertFalse(logpath.exists())
        self.assertNotIn('SSH', self.calls.read_text())

    def test_untrusted_association_state_is_not_retained(self):
        self.association_fixture()
        (self.bin / 'wpa_cli').write_text('#!/bin/sh\necho wpa_state=SYNTHETIC-SECRET\n')
        log = self.run_network()
        self.assertNotIn('minimal-linux-association-state-', log)
        self.assertNotIn('SSH', self.calls.read_text())

    def test_exited_supplicant_records_fixed_failure_and_exit_status(self):
        self.association_fixture()
        logpath = self.root / 'run/private/supplicant.log'
        (self.bin / 'wpa_supplicant').write_text(
            '#!/bin/sh\necho "Failed to read or parse configuration SYNTHETIC-SECRET" >"' +
            str(logpath) + '"\nexit 7\n')
        (self.bin / 'wpa_cli').write_text('#!/bin/sh\nexit 1\n')
        (self.bin / 'sleep').write_text('#!/bin/sh\n/bin/sleep .01\n')
        log = self.run_network()
        self.assertIn('minimal-linux-association-detail-configuration', log)
        self.assertIn('minimal-linux-association-process-exit-7', log)
        self.assertFalse(logpath.exists())
        self.assertNotIn('SSH', self.calls.read_text())

    def run_network(self, **changes):
        result = subprocess.run(['sh', str(self.script)],
                                env=dict(os.environ, CALLS=str(self.calls), **changes),
                                capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        log = (self.root / 'run/log/startup.log').read_text()
        self.assertNotIn('SYNTHETIC-SECRET', log + result.stderr.decode() + result.stdout.decode())
        return log

    def test_missing_country_stops_before_module_load(self):
        (self.profile / 'country').unlink()
        self.assertIn('failed-profile', self.run_network())
        self.assertFalse(self.calls.exists())

    def test_invalid_password_hash_stops_before_module_load(self):
        (self.profile / 'ssh_password_hash').write_text('invalid\n')
        self.assertIn('failed-profile', self.run_network())
        self.assertFalse(self.calls.exists())

    def test_loose_profile_permissions_stop_before_module_load(self):
        self.profile.chmod(0o755)
        self.assertIn('failed-profile', self.run_network())
        self.assertFalse(self.calls.exists())

    def test_unprotected_storage_stops_before_module_load(self):
        (self.root / 'run/private/storage-ready').write_text('unsafe\n')
        self.assertIn('failed-profile', self.run_network())
        self.assertFalse(self.calls.exists())

    def test_module_failure_stops_before_regulation_and_association(self):
        self.assertIn('failed-modules', self.run_network(MODULE_EXIT='1'))
        self.assertNotIn('regulatory', self.calls.read_text())
        self.assertNotIn('ASSOCIATION', self.calls.read_text())

    def test_identity_mismatch_stops_before_regulation_and_association(self):
        (self.root / 'sys/class/net/wlan0/address').write_text('02:00:00:00:00:02\n')
        self.assertIn('failed-identity', self.run_network())
        self.assertNotIn('regulatory', self.calls.read_text())
        self.assertNotIn('ASSOCIATION', self.calls.read_text())

    def test_async_radio_registration_is_allowed_before_identity_check(self):
        self.association_fixture()
        address = self.root / 'sys/class/net/wlan0/address'
        address.unlink()
        (self.bin / 'sleep').write_text(
            '#!/bin/sh\nprintf "02:00:00:00:00:01\\n" >"' + str(address) + '"\n')
        result = subprocess.run(['sh', str(self.script)],
                                env=dict(os.environ, CALLS=str(self.calls)),
                                capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('SSH', self.calls.read_text())

    def test_missing_radio_stops_before_regulation_and_association(self):
        (self.root / 'sys/class/net/wlan0/address').unlink()
        self.assertIn('failed-interface', self.run_network())
        self.assertNotIn('regulatory', self.calls.read_text())
        self.assertNotIn('ASSOCIATION', self.calls.read_text())

    def test_stock_mac_is_restored_in_ram_before_regulation(self):
        self.association_fixture()
        address = self.root / 'sys/class/net/wlan0/address'
        address.write_text('02:00:00:00:00:02\n')
        (self.bin / 'ip').write_text(
            '#!/bin/sh\necho LINK >>"$CALLS"\n'
            'if [ "$5" = address ]; then printf "%s\\n" "$6" >"' + str(address) + '"; fi\n')
        result = subprocess.run(['sh', str(self.script)],
                                env=dict(os.environ, CALLS=str(self.calls)),
                                capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls.read_text()
        self.assertLess(calls.index('LINK'), calls.index('regulatory'))
        self.assertLess(calls.index('regulatory'), calls.index('SSH'))
        self.assertEqual(address.read_text(), '02:00:00:00:00:01\n')

    def test_ineffective_mac_restore_never_associates(self):
        (self.root / 'sys/class/net/wlan0/address').write_text('02:00:00:00:00:02\n')
        self.assertIn('failed-identity', self.run_network(LINK_EXIT='0'))
        self.assertNotIn('regulatory', self.calls.read_text())
        self.assertNotIn('ASSOCIATION', self.calls.read_text())

    def test_other_sdio_device_is_never_reconfigured(self):
        (self.root / 'sys/class/net/wlan0/device/modalias').write_text('sdio:c00v02D0d0000\n')
        self.assertIn('failed-interface', self.run_network())
        self.assertNotIn('LINK', self.calls.read_text())
        self.assertNotIn('regulatory', self.calls.read_text())
        self.assertNotIn('interface', self.calls.read_text())

    def test_wrong_driver_is_never_reconfigured(self):
        (self.root / 'sys/class/net/wlan0/device/driver').unlink()
        self.assertIn('failed-interface', self.run_network())
        self.assertNotIn('LINK', self.calls.read_text())
        self.assertNotIn('regulatory', self.calls.read_text())
        self.assertNotIn('interface', self.calls.read_text())

    def test_regulatory_mismatch_never_enables_or_associates_wlan(self):
        self.assertIn('failed-regulatory', self.run_network())
        calls = self.calls.read_text()
        self.assertIn('regulatory', calls)
        self.assertNotIn('wlan0 up', calls)
        self.assertNotIn('ASSOCIATION', calls)

    def regulatory_fixture(self, output):
        (self.root / 'regulatory-output').write_text(output)
        (self.bin / 'iw').write_text('#!/bin/sh\ncat "' + str(self.root / 'regulatory-output') + '"\n')

    def separate_regulatory_fixture(self):
        self.association_fixture()
        (self.profile / 'country').write_text('00\n')
        path = self.profile / 'wpa_supplicant.conf'
        path.write_text(path.read_text().replace('country=US', 'country=00'))
        request = bytes.fromhex('060100000c000000140000000000000000000000636f756e74727900')
        reply = bytes.fromhex('10000200434e000026000000434e0000060001000c000000')
        for name, data in [('radio-country.get', request), ('radio-country.expected', reply)]:
            path = self.profile / name
            path.write_bytes(data)
            path.chmod(0o600)
        self.radio_reply = self.root / 'radio-reply'
        self.radio_reply.write_bytes(reply)
        self.global_domain = self.root / 'global-domain'
        self.global_domain.write_text('00\n')
        (self.bin / 'iw').write_text(
            '#!/bin/sh\necho "iw $*" >>"$CALLS"\n'
            'if [ "$1" = dev ]; then\n'
            ' [ "$#" = 7 ] && [ "$2 $3 $4 $5 $6" = "wlan0 vendor recvbin 0x001018 0x1" ] || exit 64\n'
            ' cat "' + str(self.radio_reply) + '"\nelse\n'
            ' printf "global\\ncountry %s: DFS-UNSET\\nphy#0\\ncountry 99: DFS-UNSET\\n" "$(cat "' +
            str(self.global_domain) + '")"\nfi\n')

    def test_world_global_and_stock_radio_mapping_are_kept_separate(self):
        self.separate_regulatory_fixture()
        result = subprocess.run(['sh', str(self.script)], env=dict(os.environ, CALLS=str(self.calls)),
                                capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls.read_text()
        self.assertIn('iw reg set 00', calls)
        self.assertIn('ignore_country_ie=1', calls)
        self.assertNotIn('iw reg set CN', calls)
        self.assertEqual(calls.count('vendor recvbin'), 2)
        self.assertIn('SSH', calls)

    def test_world_policy_requires_driver_readback_before_association(self):
        self.separate_regulatory_fixture()
        (self.root / 'sys/module/brcmfmac/parameters/ignore_country_ie').write_text('N\n')
        self.assertIn('failed-world-policy', self.run_network())
        self.assertNotIn('interface wlan0 up', self.calls.read_text())
        self.assertNotIn('SSH', self.calls.read_text())

    def test_wrong_radio_revision_blocks_association(self):
        self.separate_regulatory_fixture()
        reply = bytearray(self.radio_reply.read_bytes())
        reply[8] = 37
        self.radio_reply.write_bytes(reply)
        self.assertIn('failed-radio-regulatory', self.run_network())
        self.assertNotIn('wlan0 up', self.calls.read_text())

    def test_global_domain_change_after_dhcp_blocks_ssh(self):
        self.separate_regulatory_fixture()
        script = self.bin / 'udhcpc'
        script.write_text(script.read_text() + 'echo CN >"' + str(self.global_domain) + '"\n')
        log = self.run_network()
        self.assertIn('minimal-linux-dhcp-qualified', log)
        self.assertIn('failed-regulatory', log)
        self.assertNotIn('SSH', self.calls.read_text())

    def test_world_domain_without_radio_readback_is_refused(self):
        (self.profile / 'country').write_text('00\n')
        self.assertIn('failed-profile', self.run_network())
        self.assertFalse(self.calls.exists())

    def test_global_country_with_driver_custom_domain_can_associate(self):
        self.association_fixture()
        self.regulatory_fixture('global\ncountry US: DFS-FCC\nphy#0\ncountry 99: DFS-UNSET\n')
        result = subprocess.run(['sh', str(self.script)], env=dict(os.environ, CALLS=str(self.calls)),
                                capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('SSH', self.calls.read_text())

    def test_custom_domain_never_substitutes_for_global_country(self):
        self.regulatory_fixture('global\ncountry 00: DFS-UNSET\nphy#0\ncountry 99: DFS-UNSET\n')
        self.assertIn('failed-regulatory', self.run_network())
        self.assertNotIn('wlan0 up', self.calls.read_text())

    def test_self_managed_custom_domain_never_qualifies(self):
        self.regulatory_fixture('global\ncountry US: DFS-FCC\nphy#0 (self-managed)\ncountry 99: DFS-UNSET\n')
        self.assertIn('failed-regulatory', self.run_network())
        self.assertNotIn('wlan0 up', self.calls.read_text())

    def test_conflicting_phy_country_never_qualifies(self):
        self.regulatory_fixture('global\ncountry US: DFS-FCC\nphy#0\ncountry DE: DFS-ETSI\n')
        self.assertIn('failed-regulatory', self.run_network())
        self.assertNotIn('wlan0 up', self.calls.read_text())

    def test_missing_global_section_never_qualifies(self):
        self.regulatory_fixture('phy#0\ncountry US: DFS-FCC\n')
        self.assertIn('failed-regulatory', self.run_network())
        self.assertNotIn('wlan0 up', self.calls.read_text())

    def test_failed_readback_command_never_qualifies_partial_output(self):
        (self.bin / 'iw').write_text(
            '#!/bin/sh\nif [ "$2" = get ]; then '
            'printf "global\\ncountry US: DFS-FCC\\n"; exit 1; fi\n')
        log = self.run_network()
        self.assertIn('failed-regulatory', log)
        self.assertNotIn('minimal-linux-regulatory-qualified', log)
        self.assertNotIn('wlan0 up', self.calls.read_text())

    def test_regulatory_failure_details_are_bounded_and_exclude_network_names(self):
        self.regulatory_fixture('global\ncountry 00: DFS-UNSET\nSSID=PRIVATE-NETWORK-NAME\n' +
                                'phy#0\ncountry 99: DFS-UNSET\n' * 20)
        log = self.run_network()
        details = [line for line in log.splitlines() if line.startswith('minimal-linux-regulatory-observed-')]
        self.assertEqual(len(details), 16)
        self.assertIn('minimal-linux-regulatory-observed-global-00', details)
        self.assertNotIn('PRIVATE-NETWORK-NAME', log)
