#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Temporary point-to-point peer, run as root on the cabled development PC.

Uses only an initially down, unaddressed physical Ethernet interface. Original
MAC, addresses, administrative state and default routes are verified on exit.
The interface is temporarily isolated from host network management in its own
network namespace. No persistent configuration or service changes are made.
"""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time

PAYLOAD = bytes(range(256)) * 256
UPLOAD = b'X' * 65536
UPLOAD_SHA256 = hashlib.sha256(UPLOAD).hexdigest()
NETWORK = ipaddress.ip_network('192.0.2.0/30')


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(3)

    def log_message(self, *args):
        pass

    def reply(self, data):
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != '/probe.bin':
            self.send_error(404)
            return
        self.reply(PAYLOAD)
        self.server.download_completed = True

    def do_POST(self):
        if (self.path != '/upload' or self.headers.get('Content-Length') != '65536' or
                self.headers.get('Transfer-Encoding') is not None):
            self.send_error(400)
            return
        data = self.rfile.read(65536)
        if len(data) != 65536 or hashlib.sha256(data).hexdigest() != UPLOAD_SHA256:
            self.send_error(400)
            return
        self.reply(('sha256=' + UPLOAD_SHA256 + '\n').encode())
        self.server.upload_completed = True


def ip(*args):
    return subprocess.check_output(['ip', *args], timeout=5)


def interface_state(name):
    state = json.loads(ip('-j', 'address', 'show', 'dev', name))
    if len(state) != 1:
        raise ValueError('Expected exactly one interface')
    value = state[0]
    return {'address': value['address'], 'up': 'UP' in value['flags'],
            'mtu': value['mtu'], 'master': value.get('master'),
            'addresses': value['addr_info']}


def check_routes(routes):
    for route in routes:
        destination = route.get('dst', 'default')
        if destination != 'default' and NETWORK.overlaps(ipaddress.ip_network(destination, strict=False)):
            raise ValueError('The test subnet already has a route')


def network_controls(name):
    """Allowlist scalar interface controls; never read IPv6 stable secrets."""
    result = {}
    for protocol in ('ipv4', 'ipv6'):
        for kind in ('conf', 'neigh'):
            directory = Path('/proc/sys/net') / protocol / kind / name
            if not directory.is_dir():
                continue
            for path in directory.iterdir():
                if path.name == 'stable_secret':
                    continue
                value = path.read_text().strip()
                if not re.fullmatch(r'-?[0-9]+', value):
                    raise ValueError('Unexpected non-scalar network control')
                result[str(path)] = value
    mode = result.get('/proc/sys/net/ipv6/conf/' + name + '/addr_gen_mode', '0')
    if mode != '0':
        raise ValueError('Refusing an interface with private IPv6 address generation')
    return result


def restore_controls(saved):
    for filename, value in saved.items():
        path = Path(filename)
        if path.read_text().strip() != value:
            path.write_text(value + '\n')


def validate_peer_interface(name):
    if os.geteuid() != 0 or not hasattr(os, 'setns') or not re.fullmatch(r'[A-Za-z0-9_.-]{1,15}', name):
        raise ValueError('Root and an explicit physical Ethernet interface are required')
    device = Path('/sys/class/net') / name
    if not (device / 'device').exists() or (device / 'wireless').exists():
        raise ValueError('Refusing virtual or wireless interface')
    before = interface_state(name)
    if before['up'] or before['addresses'] or before['master'] is not None:
        raise ValueError('Interface must initially be down, unaddressed and not enslaved')
    if json.loads(ip('-j', 'neigh', 'show', 'dev', name)):
        raise ValueError('Interface has existing neighbour state')
    controls = network_controls(name)
    check_routes(json.loads(ip('-j', '-4', 'route', 'show')))
    defaults = json.loads(ip('-j', '-4', 'route', 'show', 'default'))
    if os.stat('/proc/self/ns/net').st_ino != os.stat('/proc/1/ns/net').st_ino:
        raise ValueError('Peer must start in the host network namespace')
    return before, controls, defaults


def serve_peer(server, name, seconds):
    carrier = False
    for attempt in range(20):
        carrier = 'LOWER_UP' in json.loads(ip('-j', 'link', 'show', 'dev', name))[0]['flags']
        if carrier:
            break
        time.sleep(.5)
    print(json.dumps({'peer_ready': True, 'temporary_only': True,
                      'peer_link_carrier': carrier}), flush=True)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        server.handle_request()


def restore_peer(name, namespace, moved, created, added, controls, before, defaults, server):
    if moved:
        # Failure of either operation must not skip the other cleanup.
        errors = []
        commands = ([('address', 'del', '192.0.2.2/30', 'dev', name)] if added else [])
        commands += [('link', 'set', 'dev', name, 'down'),
                     ('link', 'set', 'dev', name, 'netns', '1')]
        for command in commands:
            try:
                ip('-n', namespace, *command)
            except (OSError, subprocess.SubprocessError) as error:
                errors.append(type(error).__name__)
        if created:
            try:
                ip('netns', 'delete', namespace)
            except (OSError, subprocess.SubprocessError) as error:
                errors.append(type(error).__name__)
        try:
            restore_controls(controls)
        except OSError as error:
            errors.append(type(error).__name__)
        restored = (not errors and interface_state(name) == before and
                    network_controls(name) == controls and
                    json.loads(ip('-j', '-4', 'route', 'show', 'default')) == defaults)
        print(json.dumps({'peer_settings_restored': restored,
                          'download_completed': bool(server and server.download_completed),
                          'upload_completed': bool(server and server.upload_completed)}), flush=True)
        if not restored:
            raise ValueError('Peer restoration requires attention')
    elif created:
        ip('netns', 'delete', namespace)


def run(name, seconds):
    before, controls, defaults = validate_peer_interface(name)
    original_namespace = os.open('/proc/self/ns/net', os.O_RDONLY | os.O_CLOEXEC)
    namespace = 'k2-kernel-test-' + str(os.getpid())
    created = moved = entered = False
    server = None
    added = False
    try:
        ip('netns', 'add', namespace)
        created = True
        moved = True
        ip('link', 'set', 'dev', name, 'netns', namespace)
        descriptor = os.open('/run/netns/' + namespace, os.O_RDONLY | os.O_CLOEXEC)
        try:
            os.setns(descriptor, 0)
            entered = True
        finally:
            os.close(descriptor)
        # Mark intent first so cleanup also covers an interrupted ip command.
        added = True
        ip('address', 'add', '192.0.2.2/30', 'dev', name)
        ip('link', 'set', 'dev', name, 'up')
        server = HTTPServer(('192.0.2.2', 18080), Handler)
        server.timeout = .5
        server.download_completed = server.upload_completed = False
        serve_peer(server, name, seconds)
    finally:
        if server:
            server.server_close()
        if entered:
            os.setns(original_namespace, 0)
        os.close(original_namespace)
        restore_peer(name, namespace, moved, created, added, controls, before, defaults, server)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--interface', required=True)
    parser.add_argument('--seconds', type=int, default=900)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 1200:
        parser.error('Use a bounded lifetime of 1–1200 seconds')
    def stop(signum, frame):
        raise SystemExit(0)
    for signum in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, stop)
    run(args.interface, args.seconds)


if __name__ == '__main__':
    main()
