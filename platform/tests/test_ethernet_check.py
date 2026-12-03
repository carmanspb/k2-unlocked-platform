# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise trial Ethernet setup and cleanup with inert network tools."""
from pathlib import Path
import shlex
import sys
import unittest

import test_hardware_check as hardware_fixture


class EthernetCheck(unittest.TestCase):
    tool = hardware_fixture.HardwareCheck.tool
    run_check = hardware_fixture.HardwareCheck.run_check
    log = hardware_fixture.HardwareCheck.log

    def setUp(self):
        hardware_fixture.HardwareCheck.setUp(self)
        net = self.folder / 'net'
        net.mkdir(); (net / 'statistics').mkdir()
        for name, value in (('address', '02:00:00:00:00:01'), ('flags', '0x1002'),
                            ('carrier', '1'), ('statistics/rx_bytes', '0'), ('statistics/tx_bytes', '0')):
            (net / name).write_text(value + '\n')
        self.routes = self.folder / 'routes'
        self.routes.write_text('0.0.0.0 198.51.100.1 0.0.0.0 UG 0 0 0 wlan0\n')
        (self.folder / 'resolver').write_text('fixture resolver\n')
        self.tool('preflight', 'exit 0')
        self.tool('route', 'exec cat ' + shlex.quote(str(self.routes)))
        self.python_tool('ip', 'p=folder/"has-address"\nif p.exists(): print("inet 192.0.2.1/30")')
        self.python_tool('ifconfig', '''
a=sys.argv[1:]
with (folder/'mutations').open('a') as f:f.write(' '.join(a)+'\\n')
if a[1]=='0.0.0.0':(folder/'has-address').unlink(missing_ok=True)
elif a[1]=='down':(folder/'net/flags').write_text('0x1002')
elif a[1]=='hw':(folder/'net/address').write_text(a[3])
else:
 (folder/'has-address').touch()
 (folder/'net/flags').write_text('0x1003')
''')
        self.python_tool('wget', '''
a=sys.argv[1:]; target=Path(a[a.index('-O')+1])
if any(x.startswith('--post-file=') for x in a):
 target.write_text('sha256=d2d5af5c0316f5c2b119635386239edc87abce035f851c3f6ee127e6c3cbf435\\n')
else:target.write_bytes(bytes(range(256))*256)
for name in ['rx_bytes','tx_bytes']:
 p=folder/'net/statistics'/name;p.write_text(str(int(p.read_text())+65536))
''')
        source = (Path(__file__).resolve().parents[2] / 'compatibility-check/runtime/minimal-linux/ethernet-check').read_text()
        source = source.replace('export PATH=/usr/sbin:/usr/bin:/sbin:/bin',
                                'export PATH=' + str(self.folder / 'bin') + ':/usr/bin:/bin')
        for old, new in (('/usr/sbin/k2-hardware-check', self.folder / 'bin/preflight'),
                         ('/sys/class/net/eth0', net), ('/run/private', self.folder / 'private'),
                         ('/run/log', self.folder / 'log'), ('/tmp/resolv.conf', self.folder / 'resolver')):
            source = source.replace(old, str(new))
        self.script.write_text(source)

    def python_tool(self, name, source):
        self.tool(name, 'exec ' + shlex.quote(sys.executable) + ' - <<\'PY\' "$@"\n' +
                  'from pathlib import Path\nimport sys\nfolder=Path(' + repr(str(self.folder)) + ')\n' + source + '\nPY')

    def assert_restored(self):
        self.assertEqual((self.folder / 'net/address').read_text().strip(), '02:00:00:00:00:01')
        self.assertEqual((self.folder / 'net/flags').read_text().strip(), '0x1002')
        self.assertFalse((self.folder / 'has-address').exists())
        self.assertEqual((self.folder / 'resolver').read_text(), 'fixture resolver\n')

    def test_payloads_and_counters_pass_only_after_settings_restoration(self):
        result = self.run_check('02:00:00:00:00:02')
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assert_restored()
        self.assertIn('minimal-linux-ethernet-bidirectional-passed', self.log())
        self.assertLess(self.log().index('settings-restored'), self.log().index('bidirectional-passed'))

    def test_failed_transfer_restores_mac_addresses_and_flags(self):
        self.tool('wget', 'exit 1')
        self.assertNotEqual(self.run_check('02:00:00:00:00:02').returncode, 0)
        self.assert_restored()
        self.assertIn('settings-restored', self.log())
        self.assertNotIn('bidirectional-passed', self.log())

    def test_invalid_identity_and_existing_routes_refuse_all_mutations(self):
        self.assertNotEqual(self.run_check('not-a-mac').returncode, 0)
        for route in ('192.0.2.0 0.0.0.0 255.255.255.0 U 0 0 0 other0',
                      '192.0.0.0 0.0.0.0 255.255.0.0 U 0 0 0 other0'):
            self.routes.write_text(route + '\n')
            self.assertNotEqual(self.run_check('02:00:00:00:00:02').returncode, 0)
            self.assertFalse((self.folder / 'mutations').exists())

    def test_an_already_active_interface_is_left_untouched(self):
        (self.folder / 'net/flags').write_text('0x1003')
        self.assertNotEqual(self.run_check('02:00:00:00:00:02').returncode, 0)
        self.assertFalse((self.folder / 'mutations').exists())
