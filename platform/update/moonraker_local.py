# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Read status from Moonraker's local JSON-RPC socket."""

import json
import socket
import time

SOCKET = "/run/k2-unlocked/moonraker/moonraker.sock"


def query(method, params=None, *, timeout=2, limit=16384):
    request = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        request["params"] = params
    deadline = time.monotonic() + timeout
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        connection.connect(SOCKET)
        connection.sendall(json.dumps(request).encode() + b"\x03")
        buffer = bytearray()
        received = 0
        while received <= limit:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Moonraker status timed out")
            connection.settimeout(remaining)
            chunk = connection.recv(min(4096, limit + 1 - received))
            if not chunk:
                break
            received += len(chunk)
            if received > limit:
                break
            buffer.extend(chunk)
            while (delimiter := buffer.find(b"\x03")) != -1:
                response = json.loads(buffer[:delimiter])
                del buffer[:delimiter + 1]
                if not isinstance(response, dict):
                    raise ValueError("Invalid Moonraker status frame")
                if "id" not in response and isinstance(response.get("method"), str):
                    continue
                if type(response.get("id")) is not int or response["id"] != 1 or "result" not in response:
                    raise ValueError("Moonraker returned no status")
                return response["result"]
    raise ValueError("Incomplete or oversized Moonraker status")
