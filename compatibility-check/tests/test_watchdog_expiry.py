# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Use inert files and intercepted device operations; never opens a real watchdog."""
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]


def files(root,extra=None):
    values={'proc/cmdline':'k2_kernel_test=1 k2_restart_probe=watchdog-expiry',
            'proc/mounts':'rootfs / rootfs rw 0 0\nproc /proc proc rw 0 0\n',
            'sys/class/watchdog/watchdog0/identity':'sunxi-wdt\n',
            'sys/class/watchdog/watchdog0/state':'inactive\n',
            'sys/class/watchdog/watchdog0/nowayout':'0\n',
            'sys/class/watchdog/watchdog0/timeout':'16\n',
            'sys/class/watchdog/watchdog0/dev':'240:0\n',
            'sys/class/block/mmcblk0p4/partition':'4','sys/class/block/mmcblk0p4/ro':'1',
            'sys/class/block/mmcblk0p5/partition':'5','sys/class/block/mmcblk0p5/ro':'0',
            'run/private/slotlog-early-committed':'committed\n'}
    values.update(extra or {})
    for name,value in values.items():
        p=root/name;p.parent.mkdir(parents=True,exist_ok=True)
        if value is not None:p.write_text(value)
    device=root/'sys/bus/platform/devices/20500a0.watchdog';device.mkdir(parents=True)
    (root/'sys/class/watchdog/watchdog0/device').symlink_to(device,target_is_directory=True)


class WatchdogExpiry(unittest.TestCase):
    def test_shell_gate_refuses_unsafe_activation(self):
        cases={'valid':{},'other-mode':{'proc/cmdline':'k2_kernel_test=1 k2_restart_probe=emergency'},
               'duplicate-mode':{'proc/cmdline':'k2_kernel_test=1 k2_restart_probe=watchdog-expiry k2_restart_probe=watchdog-expiry'},
               'no-early-record':{'run/private/slotlog-early-committed':None},
               'operator':{'operator-checks.enabled':'enabled'},'active':{'sys/class/watchdog/watchdog0/state':'active\n'},
               'nowayout':{'sys/class/watchdog/watchdog0/nowayout':'1\n'},
               'other-timeout':{'sys/class/watchdog/watchdog0/timeout':'8\n'},
               'writable-A':{'sys/class/block/mmcblk0p4/ro':'0'},'protected-B':{'sys/class/block/mmcblk0p5/ro':'1'},
               'block-mount':{'proc/mounts':'device /data ext4 ro 0 0\n'}}
        for case,extra in cases.items():
            with self.subTest(case=case),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);files(root,extra)
                helper=root/'bin/k2-watchdog-expiry';helper.parent.mkdir();helper.write_text('#!/bin/sh\necho called >"$FIXTURE/invoked"\n');helper.chmod(0o700)
                source=(ROOT/'compatibility-check/runtime/diagnostic/watchdog-expiry').read_text()
                source=re.sub(r'/(?:proc|run|sys|bin)(?=/)|/operator-checks\.enabled',lambda m:str(root)+m.group(),source)
                result=subprocess.run(['/bin/sh','-c',source],env=dict(os.environ,FIXTURE=str(root)),capture_output=True,timeout=3)
                self.assertEqual(result.returncode,0 if case=='valid' else 1)
                self.assertEqual((root/'invoked').exists(),case=='valid')

    def test_native_helper_never_sets_timeout_pings_or_closes_watchdog(self):
        with tempfile.TemporaryDirectory() as directory:
            output=Path(directory)/'harness'
            subprocess.run(['gcc','-std=c11','-Os','-Wall','-Wextra','-Werror','-Wno-misleading-indentation',
                            '-o',str(output),str(ROOT/'compatibility-check/tests/fixtures/watchdog-expiry-harness.c')],check=True,capture_output=True)
            for case in ('valid','wrong-device','bad-support','bad-readback','bad-preflight'):
                with self.subTest(case=case),tempfile.TemporaryDirectory() as d:
                    root=Path(d);files(root,{'run/private/watchdog-expiry-preflight':'bad\n' if case=='bad-preflight' else 'checked\n'})
                    env=dict(os.environ,FIXTURE=str(root))
                    if case=='wrong-device':env['WRONG_DEVICE']='1'
                    if case=='bad-support':env['BAD_SUPPORT']='1'
                    if case=='bad-readback':env['BAD_TIMEOUT']='1'
                    result=subprocess.run([str(output)],env=env,capture_output=True,timeout=3)
                    armed=case in ('valid','bad-support','bad-readback')
                    self.assertEqual(result.returncode,0 if armed else 1)
                    events=(root/'events').read_text() if (root/'events').exists() else ''
                    self.assertEqual('open\n' in events,armed)
                    if armed:
                        self.assertTrue(events.endswith('held-open\n'))
                        receipt=(root/'run/private/watchdog-expiry-ready').read_text()
                        self.assertIn('watchdog-expiry-armed-timeout-16' if case=='valid' else 'verification-failed',receipt)

    def test_image_flags_select_expiry_without_emergency(self):
        spec=importlib.util.spec_from_file_location('expiry_prepare',ROOT/'compatibility-check/support/prepare-diagnostic.py')
        p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)
        from test_diagnostic import DeviceTreePolicy
        tree=p.appended_slot_log_tree(DeviceTreePolicy().tree(),True,'watchdog-expiry')
        image=p.boot_image(b'fixture-kernel',tree,'k2-plus',True,True,'watchdog-expiry')
        self.assertIn(b'k2_restart_probe=watchdog-expiry',image[64:576]);self.assertNotIn(b'k2_restart_probe=emergency',image[64:576])
        with self.assertRaises(ValueError):p.restart_flag('other')
