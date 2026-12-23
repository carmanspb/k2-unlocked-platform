# SPDX-License-Identifier: GPL-3.0-only
"""Boot firmware selection on synthetic slot inventories."""
import io
import json
import runpy
import sys
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch


class BootFirmware(unittest.TestCase):
    def setUp(self):
        self.main = runpy.run_path(str(Path(__file__).parents[1] / 'slot-trial/k2-switch.py'))['main']
        self.layout = dict(running_slot='B', normal_slot='B')
        self.values = {'boot_fastboot': 'stock'}
        self.boot = dict(STOCK_FASTBOOT='stock', STOCK_RUN_KEYS=('trial',), promote=Mock())
        self.slots = {'A': 'Creality stock', 'B': 'K2 Unlocked 1.0.0'}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        guard = runpy.run_path(str(Path(__file__).parents[1] / 'slot-trial/installation_files.py'))['update_guard']
        self.tools = dict(UDISK=Path(tmp.name), installation_files=Mock(update_guard=guard),
                          STATE=Path(tmp.name), baseline=Mock(), stock_command=Mock(), idle=Mock(),
                          require=self.require, inventory=Mock(side_effect=self.snapshot),
                          boot_session=lambda: nullcontext((self.boot, 'config', 'template')))

    @staticmethod
    def require(condition, message):
        if not condition:
            raise ValueError(message)

    def snapshot(self, *_):
        return self.values.copy(), self.layout.copy()

    def run_command(self, selection, *, tty=True):
        output = io.StringIO()
        with (patch.dict(self.main.__globals__, installer_tools=lambda: self.tools,
                         installed_system=lambda slot, *_: self.slots[slot],
                         offer_reboot=Mock(side_effect=AssertionError('unexpected reboot'))),
              patch.object(sys, 'argv', ['k2-switch', '--firmware', selection]),
              patch.object(sys.stdin, 'isatty', return_value=tty), redirect_stdout(output)):
            self.main()
        return json.loads(output.getvalue())

    def test_unversioned_overlay_and_noninteractive_get(self):
        self.slots['B'] = 'K2 Unlocked'
        self.assertEqual(self.run_command('get', tty=False), {'id': 'unlocked', 'running': 'unlocked'})
        self.boot['promote'].assert_not_called()

    def test_set_readback_and_no_reboot(self):
        self.boot['promote'].side_effect = lambda slot, **kw: self.layout.update(normal_slot=slot)
        self.assertEqual(self.run_command('creality'), {'id': 'creality', 'running': 'unlocked'})
        self.assertEqual(self.run_command('get')['id'], 'creality')
        self.run_command('creality')
        self.boot['promote'].assert_called_once()
        self.tools['idle'].assert_not_called()
        self.tools['stock_command'].assert_not_called()
        self.assertEqual(self.run_command('unlocked')['id'], 'unlocked')

    def test_ambiguous_slots_trial_and_changed_state_block_writes(self):
        for identity in ('Unknown', 'K2 Unlocked 2.0.0'):
            with patch.dict(self.slots, A=identity), self.assertRaises(SystemExit):
                self.run_command('creality')
        with patch.dict(self.values, trial='1'), self.assertRaises(SystemExit):
            self.run_command('creality')
        self.tools['inventory'].side_effect = [self.snapshot(),
                                               (dict(self.values, trial='1'), self.layout.copy())]
        with self.assertRaises(SystemExit):
            self.run_command('creality')
        self.boot['promote'].assert_not_called()

    def test_save_does_not_query_machine_readiness(self):
        self.tools['idle'].side_effect = AssertionError('Machine readiness must not be queried')
        self.boot['promote'].side_effect = lambda slot, **kw: self.layout.update(normal_slot=slot)
        self.assertEqual(self.run_command('creality'), {'id': 'creality', 'running': 'unlocked'})
        self.tools['idle'].assert_not_called()
        self.tools['stock_command'].assert_not_called()

    def test_staged_update_blocks_switch(self):
        pending = self.tools['UDISK'] / '.k2-unlocked/update/pending'
        pending.mkdir(parents=True)
        pending.parent.chmod(0o700)
        pending.chmod(0o700)
        (pending / 'update').touch()
        with self.assertRaises(SystemExit):
            self.run_command('creality')
        self.boot['promote'].assert_not_called()

    def test_failed_readback_never_reports_success(self):
        with self.assertRaises(SystemExit):
            self.run_command('creality')
