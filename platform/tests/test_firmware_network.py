"""Exercise the isolated RAM networking worker without touching network interfaces."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

UPDATE = Path(__file__).resolve().parents[1] / 'update'
sys.path.insert(0, str(UPDATE))
import firmware_network as network


class FirmwareNetwork(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(network, 'RUNTIME', self.root))
        self.record = self.enterContext(patch.object(network, 'record'))
        self.run = self.enterContext(patch.object(subprocess, 'run'))
        (self.root / 'wpa_supplicant.conf').write_text('test')
        self.enterContext(patch.object(Path, 'mkdir'))

    def commands(self):
        return [call.args[0] for call in self.run.call_args_list]

    def test_ssh_requires_existing_credentials_wifi_and_a_lease(self):
        network.connect()
        self.assertIn((network.NETWORK, '-maintenance'), self.commands())
        self.assertEqual(self.commands()[-1][0], 'udhcpc')
        self.assertIn('DHCP failed', self.record.call_args.args[0])
        (self.root / 'lease-ready').touch()
        network.connect()
        self.assertEqual(self.commands()[-1], ('/usr/sbin/dropbear', '-j', '-k', '-G', 'root',
                         '-D', '/etc/k2-unlocked/no-authorized-keys', '-r',
                         str(self.root / 'ssh/dropbear_ed25519_host_key')))
        for call in self.run.call_args_list:
            self.assertEqual(call.kwargs['stdout'], subprocess.DEVNULL)
            self.assertEqual(call.kwargs['stderr'], subprocess.DEVNULL)
            self.assertTrue(call.kwargs['check'])
            self.assertGreater(call.kwargs['timeout'], 0)

    def test_unsupported_helper_and_timeout_do_not_start_ssh_or_log_output(self):
        for error, reason in [(subprocess.CalledProcessError(2, 'private'), 'failed, exit=2'),
                              (subprocess.TimeoutExpired('private', 1), 'timed out')]:
            self.run.side_effect = [None, None, error]
            network.connect()
            self.assertEqual(self.commands()[-1], (network.NETWORK, '-maintenance'))
            self.record.assert_called_with('setup ' + reason)

    def test_offline_install_if_worker_cannot_start(self):
        log = Mock()
        with patch.object(Path, 'is_file', return_value=True), patch.object(subprocess, 'Popen', side_effect=OSError):
            self.assertIsNone(network.start(log))
        network.stop(None, log)
        self.run.assert_not_called()

    def test_success_ends_pending_worker_and_detached_sessions(self):
        log = Mock()
        with patch.object(Path, 'is_file', return_value=True), patch.object(subprocess, 'Popen') as spawn:
            worker = network.start(log)
        self.assertTrue(spawn.call_args.kwargs['start_new_session'])
        worker.poll.return_value = None
        with patch.object(os, 'killpg') as kill:
            network.stop(worker, log)
        kill.assert_called_once_with(worker.pid, network.signal.SIGTERM)
        self.assertEqual(self.commands()[-1], ['/bin/busybox', 'killall', 'dropbear', 'wpa_supplicant'])


class FirmwareNetworkPacking(unittest.TestCase):
    def test_lease_hook_requires_valid_wlan_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / 'lease-ready'
            hook = (UPDATE / 'firmware-lease').read_text().replace('/run/k2-unlocked', tmp)
            hook = hook.replace('/bin/busybox ifconfig', 'true').replace('/sbin/ip route', 'true')
            env = dict(interface='wlan0', ip='192.0.2.1', subnet='255.255.255.0', router='192.0.2.2')
            for change in [dict(interface='eth0'), dict(ip='invalid'), dict(router='192.0.2.256')]:
                result = subprocess.run(['sh', '-c', hook, 'lease', 'bound'], env=env | change)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(marker.exists())
            subprocess.run(['sh', '-c', hook, 'lease', 'bound'], env=env, check=True)
            self.assertTrue(marker.is_file())

    def test_copies_modprobe_target_and_no_saved_secrets(self):
        tools = runpy.run_path(str(UPDATE / 'prepare-maintenance-runtime.py'))
        with tempfile.TemporaryDirectory() as tmp:
            root, runtime = Path(tmp) / 'root', Path(tmp) / 'runtime'
            for name in ('sbin/ip', 'sbin/wpa_supplicant', 'usr/sbin/dropbear', 'usr/bin/dropbearkey',
                         'usr/sbin/iw', 'usr/sbin/k2-network', 'lib/firmware/regulatory.db',
                         'lib/firmware/regulatory.db.p7s', 'lib/modules/test/brcmfmac.ko', 'bin/kmod',
                         'etc/shadow', 'etc/dropbear/dropbear_ed25519_host_key', 'etc/wpa_supplicant.conf'):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text('fixture')
            (root / 'sbin/modprobe').symlink_to('../bin/kmod')
            (runtime / 'etc/k2-unlocked').mkdir(parents=True)
            tools['firmware_network'](root, runtime, tools['runtime_copier'](root, runtime))
            self.assertTrue((runtime / 'sbin/modprobe').samefile(runtime / 'bin/kmod'))
            self.assertTrue((runtime / 'lib/modules/test/brcmfmac.ko').is_file())
            self.assertTrue((runtime / 'etc/shadow').read_text().startswith('root:!:'))
            self.assertEqual((runtime / 'etc/shadow').stat().st_mode & 0o777, 0o600)
            self.assertFalse((runtime / 'etc/dropbear').exists())
            self.assertFalse((runtime / 'etc/wpa_supplicant.conf').exists())
            self.assertTrue(os.access(runtime / 'bin/firmware-lease', os.X_OK))
