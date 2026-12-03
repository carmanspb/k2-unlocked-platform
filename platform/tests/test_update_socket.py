# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check the native updater protocol over a disposable Unix socket."""

import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "platform/update"))
from update_socket import UpdateState, UpdaterServer


class UpdateSocketTests(unittest.TestCase):
    def test_install_requires_current_release_and_idle_state(self):
        finished = threading.Event()
        idle = Mock(return_value=False)
        install = Mock(side_effect=lambda *_: finished.set())
        state = UpdateState("k2-plus", "1.2.0", False, discover=Mock(), persist=Mock(), publish=Mock(),
                            idle=idle, install=install)
        state.release = {"id": "v1.3.0", "version": "1.3.0"}
        self.assertFalse(state.command({"action": "install", "release_id": "v1.0.0"})["ok"])
        idle.assert_not_called()
        self.assertFalse(state.command({"action": "install", "release_id": "v1.3.0"})["ok"])
        install.assert_not_called()
        idle.return_value = True
        self.assertTrue(state.command({"action": "install", "release_id": "v1.3.0"})["ok"])
        self.assertTrue(finished.wait(2))
        self.assertEqual(install.call_args.args[0]["id"], "v1.3.0")

    def test_subscription_manual_check_and_preference(self):
        with tempfile.TemporaryDirectory() as temporary:
            endpoint = Path(temporary) / "updater.sock"
            publication = Mock()
            preference = Mock()
            candidate = {"id": "v1.3.0", "version": "1.3.0", "notes": "Changes", "url": "private"}
            discover = Mock(return_value=candidate)
            state = UpdateState("k2-plus", "1.2.0", False, discover=discover,
                                persist=preference, publish=publication)
            with UpdaterServer(endpoint, state, (os.getuid(),)) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    with self.connect(endpoint, "subscribe") as subscription, subscription.makefile("rb") as stream:
                        self.assertIsNone(json.loads(stream.readline())["release"])
                        self.assertEqual(self.call(endpoint, "check"), {
                            "ok": True, "release": {"id": "v1.3.0", "version": "1.3.0"},
                        })
                        self.assertEqual(json.loads(stream.readline())["release"]["id"], "v1.3.0")
                        self.assertEqual(publication.call_args.args[0]["release"]["notes"], "Changes")
                        self.assertTrue(self.call(endpoint, "set_automatic", enabled=True)["ok"])
                        self.assertTrue(json.loads(stream.readline())["automatic"])
                        self.assertFalse(self.call(endpoint, "install", release_id="v1.0.0")["ok"])
                finally:
                    server.shutdown()
                    thread.join()
            preference.assert_called_once_with(True)
            discover.assert_called_once_with("1.2.0", "k2-plus")

    def connect(self, endpoint, action, **fields):
        client = socket.socket(socket.AF_UNIX)
        client.settimeout(2)
        client.connect(str(endpoint))
        client.sendall(json.dumps(dict(action=action, **fields)).encode() + b"\n")
        return client

    def call(self, endpoint, action, **fields):
        with self.connect(endpoint, action, **fields) as client, client.makefile("rb") as stream:
            return json.loads(stream.readline())
