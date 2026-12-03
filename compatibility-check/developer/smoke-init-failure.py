#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check that failed diagnostic init panics instead of trying a default init/shell."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import stat
import subprocess
import tempfile
import time


def smoke(args):
    manifest = json.loads((args.image / 'manifest.json').read_text())
    kernel = args.image / 'zImage'
    if hashlib.sha256(kernel.read_bytes()).hexdigest() != manifest['files']['zImage']:
        raise ValueError('Kernel checksum mismatch')
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location('prepare', root / 'compatibility-check/support/prepare-diagnostic.py')
    prepare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prepare)
    prepare.check_config((args.image / 'kernel.config').read_bytes())
    with tempfile.TemporaryDirectory() as temporary:
        archive = Path(temporary) / 'invalid-init.cpio'
        # An existing /init with a missing interpreter forces an exec failure.
        # This overlay is for a diskless VM only, never an assembled hardware image.
        archive.write_bytes(prepare.cpio([('init', stat.S_IFREG | 0o755,
                            b'#!/diagnostic-missing-interpreter\n', 0, 0)]))
        command = [args.qemu, '-M', 'virt', '-cpu', 'cortex-a7', '-smp', '2', '-m', '512',
                   '-nodefaults', '-display', 'none', '-monitor', 'none', '-serial', 'stdio',
                   '-no-reboot', '-kernel', str(kernel), '-initrd', str(archive),
                   '-append', 'console=ttyAMA0 panic=0']
        args.log.parent.mkdir(parents=True, exist_ok=True)
        with args.log.open('wb') as log:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
            try:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    text = args.log.read_text(errors='replace')
                    if 'Requested init /k2-diagnostic-no-fallback failed' in text:
                        if 'diagnostic-init-entered' in text:
                            raise ValueError('Negative fixture unexpectedly ran diagnostic init')
                        print(json.dumps({'diagnostic_exec_failure_observed': True,
                                          'explicit_fallback_panicked': True,
                                          'hardware_tested': False}))
                        return
                    if process.poll() is not None:
                        raise RuntimeError('VM exited without the expected fail-closed panic')
                    time.sleep(0.1)
                raise RuntimeError('Timed out waiting for fail-closed init panic')
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--qemu', default='qemu-system-arm')
    parser.add_argument('--log', type=Path, required=True)
    args = parser.parse_args()
    try:
        smoke(args)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f'Init failure smoke test failed: {error}\n')
