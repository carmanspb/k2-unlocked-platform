# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Read-only watchdog observations and fixed reset-tree bounds; no hardware access."""
import hashlib
import importlib.util
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[2]


class WatchdogStatus(unittest.TestCase):
    def run_case(self, identity='sunxi-wdt', state='inactive', nowayout='0'):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);wd=root/'watchdog0';wd.mkdir()
            for name,value in {'identity':identity,'state':state,'nowayout':nowayout,'timeout':'16','bootstatus':'0'}.items():
                (wd/name).write_text(value+'\n')
            before={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in wd.iterdir()}
            source=(ROOT/'compatibility-check/runtime/diagnostic/watchdog-status').read_text().replace('/sys/class/watchdog',str(root))
            script=root/'report';script.write_text(source)
            result=subprocess.run(['/bin/sh',str(script)],capture_output=True,text=True,check=True)
            self.assertEqual(before,{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in wd.iterdir()})
            return result.stdout
    def test_inactive_registration_is_reported_without_arming(self):
        text=self.run_case()
        for line in ('watchdog-registered-sunxi','watchdog-state inactive','watchdog-nowayout 0','watchdog-timeout 16'):
            self.assertIn(line,text)
    def test_active_device_is_reported_without_stopping(self):
        self.assertIn('watchdog-state active',self.run_case(state='active'))
    def test_unknown_identity_and_invalid_values_are_not_dumped(self):
        self.assertEqual(self.run_case(identity='unrelated-device'),'watchdog-registration-unavailable\n')
        text=self.run_case(state='unexpected-value',nowayout='not-a-number')
        self.assertNotIn('unexpected-value',text);self.assertNotIn('not-a-number',text)
        self.assertIn('watchdog-state-unavailable',text);self.assertIn('watchdog-nowayout-unavailable',text)


class WatchdogTree(unittest.TestCase):
    def setUp(self):
        spec=importlib.util.spec_from_file_location('watchdog_prepare',ROOT/'compatibility-check/support/prepare-diagnostic.py')
        self.prepare=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.prepare)
        node='/soc/watchdog@20500a0'
        self.props={(node,'compatible'):b'allwinner,sun20i-d1-wdt-reset\0allwinner,sun20i-d1-wdt\0',
                    (node,'reg'):struct.pack('>2I',0x020500a0,0x20),(node,'clock-names'):b'hosc\0losc\0',
                    (node,'status'):b'okay\0',(node,'interrupts'):struct.pack('>3I',0,63,4),
                    ('/soc/watchdog@1700400','status'):b'reserved\0'}
    def test_reviewed_reset_device_and_reserved_secondary(self):self.prepare.check_watchdog_tree(self.props)
    def test_missing_or_mutated_reset_properties_are_rejected(self):
        for key in self.props:
            for change in ('missing','altered'):
                props=dict(self.props)
                if change=='missing':props.pop(key)
                else:props[key]=b'changed\0'
                with self.subTest(key=key,change=change),self.assertRaises(ValueError):self.prepare.check_watchdog_tree(props)
