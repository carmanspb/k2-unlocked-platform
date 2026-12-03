# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise the actual readiness function against disposable loopback servers."""
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[2]


class SSHProbe(unittest.TestCase):
    def probe(self, banner):
        busybox = shutil.which('busybox')
        self.assertIsNotNone(busybox, 'Install the documented BusyBox host test dependency')
        with tempfile.TemporaryDirectory() as temporary, socket.socket() as server:
            folder = Path(temporary)
            server.bind(('127.0.0.1', 0))
            server.listen(1)
            server.settimeout(6)
            port = server.getsockname()[1]
            stop = threading.Event()
            received = []

            def serve():
                try:
                    connection, _ = server.accept()
                    with connection:
                        connection.settimeout(6)
                        if banner is None:
                            stop.wait(6)
                        else:
                            connection.sendall(banner)
                            received.append(connection.recv(1024))
                except OSError:
                    pass

            worker = threading.Thread(target=serve, daemon=True)
            worker.start()
            source = (ROOT / 'platform/rootfs/profiles/kernel-test/overlay/usr/sbin/k2-minimal-init').read_text()
            function = re.search(r'(?ms)^ssh_banner_ready\(\) \{.*?^\}', source).group()
            function = function.replace('/run/private/ssh-banner', str(folder / 'banner'))
            function = function.replace('telnet 127.0.0.1 2222', busybox + ' telnet 127.0.0.1 ' + str(port))
            try:
                result = subprocess.run(['/bin/sh', '-c', function + '\nssh_banner_ready\n'],
                                        capture_output=True, timeout=8)
            finally:
                stop.set()
                worker.join(timeout=7)
            self.assertFalse(worker.is_alive())
            self.assertFalse(any(received), 'Readiness must not send credentials or commands')
            return result

    def test_dropbear_identification_is_required(self):
        self.assertEqual(self.probe(b'SSH-2.0-dropbear_fixture\r\n').returncode, 0)
        for banner in (b'HTTP/1.1 200 OK\r\n', b''):
            with self.subTest(banner=banner):
                self.assertNotEqual(self.probe(banner).returncode, 0)

    def test_silent_listener_cannot_pass_or_wait_forever(self):
        self.assertNotEqual(self.probe(None).returncode, 0)
