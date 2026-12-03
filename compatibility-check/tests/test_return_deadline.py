# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Run the actual return coordinator with RAM fixtures and a harmless reboot stub."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
ROOT = Path(__file__).resolve().parents[2]


class ReturnDeadline(unittest.TestCase):
    def run_case(self, complete, expiry=False, activation=True):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'private').mkdir();(root/'bin').mkdir()
            if complete:(root/'private/kernel-test-checks-complete').write_text('complete\n')
            (root/'startup.log').write_text('fixture-startup\n')
            mocks={'sleep':'if [ "$1" = 1 ]; then /bin/sleep .01; else /bin/sleep .2; fi',
                   'reboot':'echo requested >"$FIXTURE/reboot"',
                   'dmesg':'echo fixture-kernel',
                   'k2-slotlog':'cat >"$FIXTURE/final-record"'}
            if expiry:
                mocks['watchdog-expiry']='echo invoked >"$FIXTURE/expiry-called"\n'
                if activation:
                    mocks['watchdog-expiry']+="printf 'watchdog-expiry-armed-timeout-16\\nwatchdog-expiry-state-active\\n' >\"$FIXTURE/private/watchdog-expiry-ready\""
                else:
                    mocks['watchdog-expiry']+='exit 1'
            for name,body in mocks.items():
                p=root/'bin'/name;p.write_text('#!/bin/sh\n'+body+'\n');p.chmod(0o700)
            source=(ROOT/'compatibility-check/runtime/diagnostic/init').read_text()
            start=source.index('    # Independent deadline:')
            end=source.index('\n# Capture early diagnostics',start)
            block=source[start:end].replace('/run/private',str(root/'private')).replace('/startup.log',str(root/'startup.log'))
            if expiry:
                block=block.replace('/watchdog-expiry &',str(root/'bin/watchdog-expiry')+' &').replace('while :; do sleep 5; done','exit 0')
            script=root/'run.sh';script.write_text('operator_checks=no\nwatchdog_expiry='+('yes' if expiry else 'no')+'\nif true; then\n'+block+'\nwait\n')
            subprocess.run(['/bin/sh',str(script)],env=dict(os.environ,PATH=str(root/'bin')+':'+os.defpath,FIXTURE=str(root)),check=True,timeout=5)
            text=(root/'final-record').read_text()
            self.assertIn('fixture-startup',text);self.assertIn('fixture-kernel',text)
            self.assertIn('kernel-test-reboot-requested',text)
            self.assertEqual('kernel-test-return-after-checks' in text,complete)
            self.assertEqual('kernel-test-deadline-reached' in text,not complete)
            self.assertEqual((root/'reboot').exists(),not expiry)
            if expiry:
                self.assertTrue((root/'expiry-called').exists())
                self.assertIn('watchdog-expiry-armed-timeout-16' if activation else 'watchdog-expiry-activation-unavailable',text)
    def test_completed_jobs_return_without_waiting_for_deadline(self):self.run_case(True)
    def test_stalled_jobs_still_hit_independent_deadline(self):self.run_case(False)

    def test_expiry_keeps_linux_running_instead_of_reboot_syscall(self):self.run_case(True,expiry=True)
    def test_expiry_failure_is_recorded_without_reboot_fallback(self):self.run_case(True,expiry=True,activation=False)
