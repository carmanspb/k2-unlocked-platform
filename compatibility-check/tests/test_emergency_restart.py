# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise the actual shell safety gate with inert proc/sysfs files, never a reset."""
import importlib.util
import os
import re
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]


class EmergencyRestart(unittest.TestCase):
    def test_ram_only_committed_read_only_probe_and_refusals(self):
        for case in ('valid','no-consent-mode','duplicate-mode','not-kernel-test','operator',
                     'uncommitted','wrong-receipt','writable-A','writable-B','block-mount','missing-B','no-partitions'):
            with self.subTest(case=case),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                flags='k2_kernel_test=1 k2_restart_probe=emergency'
                if case=='no-consent-mode':flags='k2_kernel_test=1'
                if case=='duplicate-mode':flags+=' k2_restart_probe=emergency'
                if case=='not-kernel-test':flags='k2_restart_probe=emergency'
                fields={'proc/cmdline':flags,'proc/sysrq-trigger':'',
                        'proc/mounts':'rootfs / rootfs rw 0 0\nproc /proc proc rw 0 0\n',
                        'run/private/kernel-test-final-committed':'committed\n'}
                if case=='wrong-receipt':fields['run/private/kernel-test-final-committed']='not-committed\n'
                if case=='uncommitted':del fields['run/private/kernel-test-final-committed']
                if case=='block-mount':fields['proc/mounts']+='device /data ext4 ro 0 0\n'
                if case=='operator':fields['operator-checks.enabled']='enabled\n'
                if case!='no-partitions':
                    for number in (4,5):
                        if case=='missing-B' and number==5:continue
                        fields['sys/class/block/mmcblk0p'+str(number)+'/partition']=str(number)
                        fields['sys/class/block/mmcblk0p'+str(number)+'/ro']='0' if case==('writable-A' if number==4 else 'writable-B') else '1'
                for name,value in fields.items():
                    p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(value)
                source=(ROOT/'compatibility-check/runtime/diagnostic/emergency-restart').read_text()
                source=re.sub(r'/(?:proc|run|sys)(?=/)|/operator-checks\.enabled',lambda m:str(root)+m.group(),source)
                script=root/'probe';script.write_text(source)
                result=subprocess.run(['/bin/sh',str(script)],capture_output=True,timeout=3)
                self.assertEqual(result.returncode,1)  # An inert write returns; a real reset would not.
                self.assertEqual((root/'proc/sysrq-trigger').read_text(),'b' if case=='valid' else '')

    def test_image_probe_is_explicit_and_guarded(self):
        spec=importlib.util.spec_from_file_location('probe_prepare',ROOT/'compatibility-check/support/prepare-diagnostic.py')
        p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)
        from test_diagnostic import DeviceTreePolicy
        tree=DeviceTreePolicy().tree()
        changed=p.appended_slot_log_tree(tree,True,True)
        self.assertIn(b'k2_restart_probe=emergency',changed)
        image=p.boot_image(b'fixture-kernel',changed,'k2-plus',True,True,True)
        self.assertIn(b'k2_restart_probe=emergency',image[64:576])
        for args in ((False,False,'k2-plus'),(True,False,'k2-plus'),(True,True,'k2-pro')):
            with self.assertRaises(ValueError):p.boot_image(b'fixture-kernel',tree,args[2],args[0],args[1],True)
        with self.assertRaises(ValueError):p.appended_slot_log_tree(tree,False,True)
        with self.assertRaises(ValueError):p.appended_slot_log_tree(changed,True,False)
