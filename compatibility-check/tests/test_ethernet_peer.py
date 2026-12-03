# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise the peer wire protocol and cleanup without touching interfaces."""
from http.client import HTTPConnection
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('ethernet_peer', ROOT / 'compatibility-check/developer/ethernet-peer.py')
peer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(peer)


class EthernetPeer(unittest.TestCase):
    def request(self, method, path, body=None, headers=None):
        server = peer.HTTPServer(('127.0.0.1', 0), peer.Handler)
        server.timeout = 3
        server.download_completed = server.upload_completed = False
        worker = threading.Thread(target=server.handle_request)
        worker.start()
        try:
            client = HTTPConnection('127.0.0.1', server.server_port, timeout=3)
            client.request(method, path, body=body, headers=headers or {})
            response = client.getresponse()
            result = response.status, response.read()
            client.close()
            worker.join(4)
            self.assertFalse(worker.is_alive())
            return result, server.download_completed, server.upload_completed
        finally:
            server.server_close()

    def test_both_directions_require_the_exact_test_payload(self):
        result, downloaded, uploaded = self.request('GET', '/probe.bin')
        self.assertEqual(result, (200, peer.PAYLOAD))
        self.assertTrue(downloaded)
        self.assertFalse(uploaded)
        result, downloaded, uploaded = self.request('POST', '/upload', peer.UPLOAD)
        self.assertEqual(result, (200, ('sha256=' + peer.UPLOAD_SHA256 + '\n').encode()))
        self.assertTrue(uploaded)
        self.assertFalse(downloaded)

    def test_trial_payload_survives_real_busybox_post_file(self):
        busybox = os.environ.get('K2_TEST_BUSYBOX') or shutil.which('busybox')
        self.assertIsNotNone(busybox, 'Install the documented BusyBox test dependency')
        source = (ROOT / 'compatibility-check/runtime/minimal-linux/ethernet-check').read_text()
        function = re.search(r'(?ms)^upload_payload\(\) \{.*?^\}', source).group()
        with tempfile.TemporaryDirectory() as temporary:
            payload = Path(temporary) / 'payload'
            function = function.replace('/run/private/ethernet-upload', str(payload))
            subprocess.run(['/bin/sh', '-c', function + '\nupload_payload'], check=True)
            self.assertEqual(payload.read_bytes(), peer.UPLOAD)
            server = peer.HTTPServer(('127.0.0.1', 0), peer.Handler)
            server.upload_completed = server.download_completed = False
            server.timeout = 4
            worker = threading.Thread(target=server.handle_request)
            worker.start()
            try:
                result = subprocess.run([busybox, 'wget', '-Y', 'off', '-T', '3', '--post-file=' + str(payload),
                                         '-O', '-', 'http://127.0.0.1:' + str(server.server_port) + '/upload'],
                                        capture_output=True, timeout=5,
                                        env=dict(os.environ, http_proxy='http://127.0.0.1:9'))
                worker.join(5)
                self.assertFalse(worker.is_alive())
                self.assertEqual(result.returncode, 0, result.stderr.decode())
                self.assertEqual(result.stdout.decode().strip(), 'sha256=' + peer.UPLOAD_SHA256)
                self.assertTrue(server.upload_completed)
            finally:
                server.server_close()
        for data in (b'short', bytes([1])*65536):
            result, _, uploaded = self.request('POST', '/upload', data)
            self.assertEqual(result[0], 400)
            self.assertFalse(uploaded)
        result, downloaded, _ = self.request('GET', '/unrelated')
        self.assertEqual(result[0], 404)
        self.assertFalse(downloaded)

    def test_route_conflicts_include_broader_networks(self):
        peer.check_routes([{'dst': 'default'}, {'dst': '198.51.100.0/24'}])
        for prefix in ('192.0.2.0/30', '192.0.2.0/24', '192.0.0.0/16'):
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                peer.check_routes([{'dst': prefix}])

    def failed_setup(self, cleanup_error=False):
        root, device = mock.MagicMock(), mock.MagicMock()
        root.__truediv__.return_value = device
        device.__truediv__.side_effect = lambda name: SimpleNamespace(exists=lambda: name == 'device')
        before = dict(address='fixture-mac', up=False, mtu=1500, master=None, addresses=[])
        def ip(*args):
            if cleanup_error and args[0] == '-n' and args[2:4] == ('address', 'del'):
                raise subprocess.CalledProcessError(1, 'synthetic-ip')
            return b'[]' if args[0] == '-j' else b''
        with mock.patch.object(peer, 'Path', return_value=root), \
                mock.patch.object(peer.os, 'geteuid', return_value=0), \
                mock.patch.object(peer.os, 'stat', return_value=SimpleNamespace(st_ino=1)), \
                mock.patch.object(peer.os, 'open', side_effect=[123, 124]), \
                mock.patch.object(peer.os, 'close'), mock.patch.object(peer.os, 'setns') as setns, \
                mock.patch.object(peer, 'interface_state', return_value=before), \
                mock.patch.object(peer, 'network_controls', return_value={}), \
                mock.patch.object(peer, 'restore_controls') as restore, \
                mock.patch.object(peer, 'HTTPServer', side_effect=ValueError('synthetic-listener-failure')), \
                mock.patch.object(peer, 'ip', side_effect=ip) as commands, \
                mock.patch('builtins.print') as output:
            with self.assertRaisesRegex(ValueError, 'restoration' if cleanup_error else 'synthetic-listener'):
                peer.run('fixture0', 1)
            calls = [call.args for call in commands.call_args_list]
            self.assertTrue(any(x[0] == '-n' and x[2:] == ('link', 'set', 'dev', 'fixture0', 'down') for x in calls))
            self.assertTrue(any(x[0] == '-n' and x[2:] == ('link', 'set', 'dev', 'fixture0', 'netns', '1') for x in calls))
            self.assertTrue(any(x[:2] == ('netns', 'delete') for x in calls))
            self.assertEqual(setns.call_args_list[-1].args, (123, 0))
            restore.assert_called_once_with({})
            self.assertEqual(json.loads(output.call_args.args[0])['peer_settings_restored'], not cleanup_error)

    def test_listener_failure_still_restores_namespace_and_interface(self):
        self.failed_setup()

    def test_one_cleanup_failure_does_not_skip_remaining_restoration(self):
        self.failed_setup(cleanup_error=True)
