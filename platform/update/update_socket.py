# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Serve update state to the authorized native touchscreen client."""

import json
import socket
import socketserver
import struct
import threading

MAX_MESSAGE = 65536
CHECK_INTERVAL = 24 * 60 * 60


class UpdateState:
    def __init__(self, model, version, automatic, *, discover, persist, publish, idle=None, install=None):
        self.model, self.version = model, version
        self.automatic = automatic
        self.discover, self.persist, self.publish = discover, persist, publish
        self.release = None
        self.changed = threading.Condition()
        self.check_lock = threading.Lock()
        self.wake = threading.Event()
        self.last_check = "never"
        self.idle, self.install = idle, install
        self.installing = False
        self.progress = {}

    def check(self):
        with self.check_lock:
            try:
                release = self.discover(self.version, self.model)
            except (OSError, ValueError):
                with self.changed:
                    self.last_check = "failed"
                    self.release = None
                    self.publish(self.available())
                    self.changed.notify_all()
                raise
            with self.changed:
                self.release = release
                self.last_check = "checked"
                self.publish(self.available())
                self.changed.notify_all()
                return self.public_release()

    def public_release(self):
        return {key: self.release[key] for key in ("id", "version")} if self.release else None

    def available(self):
        result = self.public_release()
        if result:
            result["notes"] = self.release["notes"]
        return {"model": self.model, "installed_version": self.version, "last_check": self.last_check,
                "release": result}

    def snapshot(self):
        return {"type": "state", "automatic": self.automatic, "release": self.public_release(), **self.progress}

    def progress_update(self, stage, message, percent):
        with self.changed:
            self.progress = {"stage": stage, "message": message, "percent": percent}
            self.changed.notify_all()

    def install_release(self, release):
        try:
            self.install(release, self.progress_update)
        except (OSError, ValueError):
            self.progress_update("failed", "Unable to prepare the firmware update.", 0)
        finally:
            with self.changed:
                self.installing = False

    def command(self, request):
        action = request.get("action")
        if action == "check" and set(request) == {"action"}:
            return {"ok": True, "release": self.check()}
        if action == "set_automatic" and set(request) == {"action", "enabled"} and type(request["enabled"]) is bool:
            with self.changed:
                self.persist(request["enabled"])
                self.automatic = request["enabled"]
                self.wake.set()
                self.changed.notify_all()
            return {"ok": True}
        if action == "install" and set(request) == {"action", "release_id"}:
            with self.changed:
                if not self.release or request["release_id"] != self.release["id"]:
                    return {"ok": False, "error": "The selected firmware release is no longer available."}
                if self.installing:
                    return {"ok": False, "error": "A firmware update is already being prepared."}
                if self.idle is None or self.install is None or self.idle() is not True:
                    return {"ok": False, "error": "The printer is busy or its state is unknown."}
                self.installing = True
                threading.Thread(target=self.install_release, args=(self.release.copy(),), daemon=True).start()
            return {"ok": True}
        return {"ok": False, "error": "Invalid firmware updater request."}

    def schedule(self):
        while True:
            self.wake.clear()
            with self.changed:
                automatic = self.automatic
            if automatic:
                try:
                    self.check()
                except (OSError, ValueError):
                    pass
            self.wake.wait(CHECK_INTERVAL if automatic else None)


class UpdaterHandler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            self.respond()
        except OSError:
            # A touchscreen restart can disconnect a subscription at any time.
            return

    def respond(self):
        self.connection.settimeout(5)
        line = self.rfile.readline(MAX_MESSAGE + 1)
        if not line.endswith(b"\n") or len(line) > MAX_MESSAGE:
            return
        request = None
        try:
            request = json.loads(line)
        except ValueError:
            pass
        if request == {"action": "subscribe"}:
            self.subscribe()
            return
        try:
            if not isinstance(request, dict):
                raise ValueError("Invalid firmware update request")
            response = self.server.state.command(request)
        except (OSError, ValueError):
            response = {"ok": False, "error": "Firmware update request could not be completed."}
        self.send(response)

    def send(self, record):
        self.wfile.write(json.dumps(record, ensure_ascii=True).encode() + b"\n")

    def subscribe(self):
        state = self.server.state
        while True:
            with state.changed:
                snapshot = state.snapshot()
            self.send(snapshot)
            with state.changed:
                state.changed.wait_for(lambda: state.snapshot() != snapshot, timeout=30)


class UpdaterServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    request_queue_size = 8

    def __init__(self, path, state, allowed):
        self.state = state
        self.allowed = frozenset(allowed)
        self.workers = threading.BoundedSemaphore(12)
        super().__init__(str(path), UpdaterHandler)

    def verify_request(self, request, _address):
        identity = request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _, uid, _ = struct.unpack("3i", identity)
        return uid in self.allowed

    def process_request(self, request, address):
        if not self.workers.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.workers.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.workers.release()
