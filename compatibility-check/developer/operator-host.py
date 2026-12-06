#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Observe the diagnostic USB serial gadget and send one RAM-only Wi-Fi profile.

Run on the development PC. Supply a single private JSON line on stdin containing
ssid_hex and psk_hex; never put credentials in argv or save this input in a log.
A generic USB serial driver for 0525:a4a6 must already be available.
"""
import json
import os
from pathlib import Path
import re
import select
import stat
import sys
import termios
import time
import tty


def envelope(data):
    profile = json.loads(data)
    if not isinstance(profile, dict) or set(profile) != {'ssid_hex', 'psk_hex'}:
        raise ValueError('Expected the fixed Wi-Fi profile fields')
    ssid, psk = profile['ssid_hex'], profile['psk_hex']
    if not isinstance(ssid, str) or not isinstance(psk, str) or not re.fullmatch(r'(?:[0-9a-f]{2}){1,32}', ssid) or not re.fullmatch(r'[0-9a-f]{64}', psk):
        raise ValueError('Invalid fixed Wi-Fi profile encoding')
    return ('K2WIFI1 ' + ssid + ' ' + psk + '\n').encode('ascii')


def diagnostic_tty():
    found = []
    for entry in Path('/sys/class/tty').glob('ttyUSB*'):
        device = (entry / 'device').resolve()
        for parent in (device, *device.parents):
            try:
                if (parent / 'idVendor').read_text().strip() == '0525' and (parent / 'idProduct').read_text().strip() == 'a4a6' and (parent / 'product').read_text().strip() == 'Kernel diagnostic logs':
                    found.append(entry)
                    break
            except OSError:
                pass
    if len(found) > 1:
        raise ValueError('Ambiguous diagnostic USB devices')
    return found[0] if found else None


def verify_usb_device(entry):
    major, minor = map(int, (entry / 'dev').read_text().strip().split(':'))
    path = '/dev/' + entry.name
    expected = os.makedev(major, minor)
    info = os.lstat(path)
    if not stat.S_ISCHR(info.st_mode) or info.st_rdev != expected:
        raise ValueError('Unexpected USB character device')
    return path, expected


def send_profile(fd, pending):
    view = memoryview(pending)
    while view:
        if not select.select([], [fd], [], 2)[1]:
            raise ValueError('USB profile write timed out')
        written = os.write(fd, view)
        if written <= 0:
            raise ValueError('USB profile write failed')
        view = view[written:]
    pending[:] = bytes(len(pending))


def restore_usb_terminal(fd, previous):
    if fd is not None:
        try:
            if previous is not None:
                termios.tcsetattr(fd, termios.TCSANOW, previous)
        except OSError:
            pass
        os.close(fd)


def observe(profile, output):
    pending = bytearray(profile)
    fd = None
    previous = None
    sent = False
    tail = b''
    total = 0
    deadline = time.monotonic() + 360
    try:
        while time.monotonic() < deadline and total < 32 * 1024 * 1024:
            if fd is None:
                entry = diagnostic_tty()
                if entry is None:
                    time.sleep(.1)
                    continue
                path, expected = verify_usb_device(entry)
                fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK | os.O_NOFOLLOW)
                info = os.fstat(fd)
                if not stat.S_ISCHR(info.st_mode) or info.st_rdev != expected:
                    raise ValueError('USB device changed while opening')
                previous = termios.tcgetattr(fd)
                tty.setraw(fd)
            if not select.select([fd], [], [], .2)[0]:
                continue
            try:
                chunk = os.read(fd, min(65536, 32 * 1024 * 1024 - total))
            except BlockingIOError:
                continue
            if not chunk:
                break
            # A profile echo would be a privacy failure. Never forward it.
            combined = tail + chunk
            if b'K2WIFI1 ' in combined:
                raise ValueError('Unexpected credential echo; capture stopped')
            output.write(chunk)
            output.flush()
            total += len(chunk)
            tail = combined[-256:]
            if not sent and b'network-USB-settings-ready' in combined:
                sent = True
                send_profile(fd, pending)
    finally:
        pending[:] = bytes(len(pending))
        restore_usb_terminal(fd, previous)
    return sent


def main():
    os.umask(0o077)
    try:
        line = sys.stdin.buffer.readline(513)
        if len(line) > 512 or not line.endswith(b'\n'):
            raise ValueError('Missing or oversized private profile')
        profile = envelope(line)
        del line
        return 0 if observe(profile, sys.stdout.buffer) else 1
    except (OSError, ValueError, json.JSONDecodeError):
        # Never print exceptions that might contain input text.
        print('Operator USB session stopped; no credential details printed.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
