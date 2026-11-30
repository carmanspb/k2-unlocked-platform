#!/usr/bin/env python3
"""Prepare a private platform-state seed locally; never install or activate it."""
import argparse
import ctypes
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

spec = importlib.util.spec_from_file_location('platform_private_inputs', Path(__file__).with_name('private-inputs.py'))
private = importlib.util.module_from_spec(spec)
spec.loader.exec_module(private)


def publish_directory(source, target):
    """Linux atomic publication with no replacement, including empty targets."""
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        rename = libc.renameat2
    except AttributeError:
        raise OSError(errno.ENOSYS, 'Atomic no-replace directory publication is unavailable') from None
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(source), -100, os.fsencode(target), 1) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def stock_ethernet_mac(path):
    baseline = json.loads(private.private_read(Path(path), 256 * 1024))
    private.require(isinstance(baseline, dict) and baseline.get('schema') == 2 and baseline.get('errors') == [],
                    'Use a complete stock baseline')
    network = baseline.get('network')
    private.require(isinstance(network, dict) and isinstance(network.get('eth0'), dict),
                    'Stock baseline lacks an Ethernet identity')
    mac = network['eth0'].get('address')
    private.require(isinstance(mac, str) and re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', mac) and
                    mac != '00:00:00:00:00:00' and not int(mac[:2], 16) & 1,
                    'Stock baseline has no valid unicast Ethernet identity')
    return (mac + '\n').encode()


def create(output, password, hostname='k2-unlocked', stock_baseline=None):
    output = private.private_output(output)
    private.require(not output.exists(), 'Refusing to replace existing platform settings or host keys')
    private.require(isinstance(hostname, str) and re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', hostname),
                    'Hostname must be a single lowercase DNS label')
    ethernet = stock_ethernet_mac(stock_baseline) if stock_baseline is not None else None
    hashed = private.password_hash(password)
    # This is an isolated seed. Distribution activation chooses the compatible
    # persistent state and binds only the platform-owned subdirectories.
    files = {'system/platform/hostname': (hostname + '\n').encode(),
             'system/platform/schema': b'2\n',
             'system/platform/private/root-password.sha512': hashed,
             'system/root-home/.profile': b'umask 077\n'}
    if ethernet is not None:
        files['system/platform/network/eth0.mac'] = ethernet
    shared = {name: '/mnt/UDISK/printer_data/' + name for name in ('gcodes', 'timelapse')}
    links = {f'printer_data/{name}': target for name, target in shared.items()}
    links.update({f'system/root-home/{name}': target for name, target in {
        **shared, 'system': '/mnt/UDISK/.k2-unlocked/system',
        'printer_data': '/mnt/UDISK/.k2-unlocked/printer_data',
    }.items()})
    links.update({'printer_data/logs': '/var/log/k2-unlocked', 'printer_data/comms': '/run/k2-unlocked'})
    with tempfile.TemporaryDirectory(prefix='.k2-platform-seed-', dir=output.parent) as temporary:
        scratch = Path(temporary)
        for name, data in files.items():
            path = scratch / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            # pathlib creates intermediate parents with its default mode.
            for parent in path.parents:
                if parent == scratch:
                    break
                parent.chmod(0o700)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        for name in ('printer_data/config/macros', 'printer_data/config/cartographer',
                     'printer_data/database', 'system/platform/network', 'system/camera',
                     'system/creality-bridge/private'):
            (scratch / name).mkdir(mode=0o700, parents=True, exist_ok=True)
        for directory in scratch.rglob('*'):
            if directory.is_dir():
                directory.chmod(0o700)
        for name, target in links.items():
            (scratch / name).symlink_to(target)
        manifest = {'schema': 2, 'profile': 'k2-platform-state-seed',
                    'contains_credentials': True, 'distributable': False,
                    'contains_printer_identity': ethernet is not None,
                    'installable': False, 'hardware_qualified': False,
                    'links': links,
                    'files': {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
                    'scope': 'Private platform seed only; optional explicit network-identity import, no partition mounts, activation or host keys.'}
        path = scratch / 'manifest.json'
        path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
        path.chmod(0o600)
        # Rename the new private tree as a unit. Never merge it over live state.
        # Output is checked again because credential preparation can take time.
        private.require(not output.exists() and not output.is_symlink(), 'Output appeared during preparation')
        publish_directory(scratch, output)
    print('Prepared private platform-state seed; nothing installed or activated.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--password-file', required=True, type=Path,
                        help='Owned 0600 UTF-8 file containing the chosen root password')
    parser.add_argument('--output', required=True, type=Path, help='New private directory outside Git')
    parser.add_argument('--hostname', default='k2-unlocked')
    parser.add_argument('--stock-baseline', type=Path, help='Optional private complete stock baseline for Ethernet MAC preservation')
    args = parser.parse_args()
    try:
        data = private.private_read(args.password_file, 129)
        password = data.removesuffix(b'\n').decode('utf-8')
        create(args.output, password, args.hostname, args.stock_baseline)
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        parser.exit(1, 'Private platform seed preparation failed; check inputs and output permissions.\n')


if __name__ == '__main__':
    main()
