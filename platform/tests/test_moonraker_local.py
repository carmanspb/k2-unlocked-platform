# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise the framed Moonraker status protocol without printer I/O."""

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "platform/services/platform"))
import moonraker_local


class MoonrakerLocal(unittest.TestCase):
    def test_fragmented_status_and_read_only_request(self):
        client = MagicMock()
        client.recv.side_effect = [b'{"method":"notify_klippy_ready"}\x03{"id":1,"result":',
                                   b'{"status":{}}}\x03']
        with patch.object(moonraker_local.socket, "socket") as sockets:
            sockets.return_value.__enter__.return_value = client
            self.assertEqual(moonraker_local.query("printer.objects.query", {"objects": {"webhooks": ["state"]}}),
                             {"status": {}})
        request = client.sendall.call_args.args[0]
        self.assertTrue(request.endswith(b"\x03"))
        self.assertEqual(json.loads(request[:-1]), {
            "jsonrpc": "2.0", "id": 1, "method": "printer.objects.query",
            "params": {"objects": {"webhooks": ["state"]}},
        })
        client.connect.assert_called_once_with(moonraker_local.SOCKET)

    def test_incomplete_oversized_and_error_frames_fail(self):
        for chunks in ([b"{}"], [b"x" * 31], [b'{"id":1,"error":{}}\x03']):
            with self.subTest(chunks=chunks), patch.object(moonraker_local.socket, "socket") as sockets:
                client = sockets.return_value.__enter__.return_value
                client.recv.side_effect = chunks + [b""]
                with self.assertRaises(ValueError):
                    moonraker_local.query("server.info", limit=30)
