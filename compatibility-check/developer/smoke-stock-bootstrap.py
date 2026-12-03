#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Reproduce the stock bootstrap in a disposable ARM VM, never printer storage."""
import argparse
import hashlib
import importlib.util
import json
import os
import stat
import subprocess
import tarfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--stock-userspace', type=Path, required=True)
parser.add_argument('--bootstrap', type=Path, required=True)
parser.add_argument('--image', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--qemu', default='qemu-system-arm')
parser.add_argument('--cc', default='arm-linux-gnueabihf-gcc')
parser.add_argument('--case', choices=('fixed', 'held-script'), default='fixed')
args = parser.parse_args()
if not __debug__:
    parser.error('This regression test requires Python assertions enabled')
s = importlib.util.spec_from_file_location('p', ROOT / 'compatibility-check/support/prepare-diagnostic.py')
p = importlib.util.module_from_spec(s)
s.loader.exec_module(p)
stock = args.stock_userspace.resolve()
bundle = args.bootstrap.resolve() / 'diagnostic-root.tar'
bootstrap_manifest = json.loads((args.bootstrap / 'manifest.json').read_text())
assert (
    hashlib.sha256(bundle.read_bytes()).hexdigest()
    == bootstrap_manifest['files']['diagnostic-root.tar']
)
image_manifest = json.loads((args.image / 'manifest.json').read_text())
assert (
    hashlib.sha256((args.image / 'zImage').read_bytes()).hexdigest()
    == image_manifest['files']['zImage']
)
p.check_config((args.image / 'kernel.config').read_bytes())
assert 'CONFIG_ARCH_VIRT=y' in (args.image / 'kernel.config').read_text().splitlines()
stock_manifest = json.loads((stock / 'manifest.json').read_text())
assert set(stock_manifest) == {
    'bin/busybox',
    'lib/ld-linux-armhf.so.3',
    'lib/librt.so.1',
    'lib/libpthread.so.0',
    'lib/libcrypt.so.1',
    'lib/libm.so.6',
    'lib/libresolv.so.2',
    'lib/libc.so.6',
}
out = args.output.resolve()
out.mkdir(parents=True, exist_ok=False)
out.chmod(0o700)


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, capture_output=True, **kw)


root = out / 'root-staging'
root.mkdir()
for name in [
    'bin',
    'sbin',
    'usr',
    'usr/sbin',
    'lib',
    'dev',
    'proc',
    'sys',
    'tmp',
    'mnt',
    'mnt/UDISK',
    'etc',
]:
    (root / name).mkdir(exist_ok=True)
for name, want in stock_manifest.items():
    data = (stock / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == want
    (root / name).write_bytes(data)
    (root / name).chmod(0o755)
for name in ['sh', 'mount', 'umount', 'cp', 'mkdir', 'sleep']:
    (root / 'bin' / name).symlink_to('busybox')
(root / 'usr/sbin/chroot').symlink_to('../../bin/busybox')
(root / 'etc/mtab').symlink_to('/proc/mounts')
ud = out / 'udisk-staging'
ud.mkdir()
base = ud / 'k2-unlocked-stock-control'
base.mkdir(mode=0o700)
with tarfile.open(bundle) as tar:
    for e in tar.getmembers():
        path = base / e.name
        assert not e.name.startswith('/') and '..' not in Path(e.name).parts
        assert e.name in ('bootstrap', 'finish', 'root') or e.name.startswith('root/')
        if e.issym():
            assert e.name.startswith('root/bin/') and e.linkname == 'busybox'
        if e.isdir():
            path.mkdir()
            path.chmod(e.mode)
        elif e.issym():
            path.symlink_to(e.linkname)
        elif e.isreg():
            path.write_bytes(tar.extractfile(e).read())
            path.chmod(e.mode)
        else:
            assert e.ischr() and e.name == 'root/dev/console'
if args.case == 'held-script':
    # Negative fixture: the source script itself keeps the read-only mount busy.
    (base / 'bootstrap').write_text(
        "#!/bin/sh\nset -eu\nexport PATH=/bin:/sbin:/usr/bin:/usr/sbin\n/bin/mount -t tmpfs -o size=16m,mode=0700 tmpfs /tmp\n/bin/mkdir /tmp/k2-control-root\n/bin/cp -a /mnt/UDISK/k2-unlocked-stock-control/root/. /tmp/k2-control-root/\n/bin/umount /mnt/UDISK\nexec /usr/sbin/chroot /tmp/k2-control-root /bin/busybox sh /init\n"
    )
rf = out / 'root.ext4'
uf = out / 'udisk.ext4'
for f, size, staging, label in [(rf, 64, root, 'ROOT_FIXTURE'), (uf, 256, ud, 'UDISK')]:
    with f.open('wb') as h:
        h.truncate(size * 1024 * 1024)
    run(['mkfs.ext4', '-q', '-F', '-L', label, '-d', str(staging), str(f)])
commands = out / 'nodes.debugfs'
commands.write_text('cd /k2-unlocked-stock-control/root/dev\nmknod console c 5 1\n')
run(['debugfs', '-w', '-f', str(commands), str(uf)])
disk = out / 'disposable.img'
with disk.open('wb') as h:
    h.truncate(328 * 1024 * 1024)
run(
    ['sfdisk', str(disk)],
    input=b'label: gpt\nstart=2048,size=131072,name=rootfsA\nstart=133120,size=524288,name=UDISK\n',
)
with disk.open('r+b') as dst:
    for off, f in [(2048 * 512, rf), (133120 * 512, uf)]:
        dst.seek(off)
        with f.open('rb') as src:
            while chunk := src.read(1024 * 1024):
                dst.write(chunk)
protected = hashlib.sha256(disk.read_bytes()[: 133120 * 512]).hexdigest()
c = out / 'enter.c'
c.write_text(
    r'''
#include <sys/mount.h>
#include <sys/stat.h>
#include <unistd.h>
#include <stdio.h>
#include <stdlib.h>
#include <errno.h>
int main(void) {
 if(mount("/dev/vda1","/stockroot","ext4",MS_RDONLY,"noload")){perror("fixture-root");return 10;}
 if(mount("devtmpfs","/stockroot/dev","devtmpfs",0,NULL)){perror("fixture-dev");return 11;}
 if(symlink("vda2","/stockroot/dev/mmcblk0p14") && errno!=EEXIST){perror("fixture-alias");return 12;}
 if(chroot("/stockroot") || chdir("/")){perror("fixture-chroot");return 13;}
 puts("stock-shell-control-entering");fflush(stdout);
 execl("/bin/sh","/bin/sh","-ec","/bin/mount -t ext4 -o ro,noload /dev/mmcblk0p14 /mnt/UDISK; exec /bin/sh /mnt/UDISK/k2-unlocked-stock-control/bootstrap",(char*)0);
 perror("fixture-exec");return 14;
}
'''
)
exe = out / 'enter'
run(
    [
        args.cc,
        '-static',
        '-Os',
        '-s',
        f'-ffile-prefix-map={out}=.',
        str(c),
        '-o',
        str(exe),
    ]
)
init = b'''#!/bin/sh
export PATH=/bin
mount -t devtmpfs devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mkdir /stockroot
exec /vm-enter
'''
cpio = out / 'overlay.cpio'
cpio.write_bytes(
    p.cpio(
        [
            ('init', stat.S_IFREG | 0o755, init, 0, 0),
            ('vm-enter', stat.S_IFREG | 0o755, exe.read_bytes(), 0, 0),
        ]
    )
)
log = out / 'console.log'
env = os.environ.copy()
cmd = [
    args.qemu,
    '-M',
    'virt',
    '-cpu',
    'cortex-a7',
    '-smp',
    '2',
    '-m',
    '512',
    '-nodefaults',
    '-display',
    'none',
    '-monitor',
    'none',
    '-serial',
    'stdio',
    '-no-reboot',
    '-kernel',
    str((args.image / 'zImage').resolve()),
    '-initrd',
    str(cpio),
    '-append',
    'console=ttyAMA0 panic=0',
    '-blockdev',
    json.dumps(
        {
            'driver': 'file',
            'filename': str(disk),
            'node-name': 'fixture-file',
            'cache': {'direct': True, 'no-flush': False},
        }
    ),
    '-blockdev',
    json.dumps({'driver': 'raw', 'file': 'fixture-file', 'node-name': 'fixture'}),
    '-device',
    'virtio-blk-device,drive=fixture',
]
with log.open('wb') as stream:
    vm = subprocess.Popen(
        cmd, env=env, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream
    )
    try:
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            text = log.read_text(errors='replace')
            if 'diagnostic-startup-complete' in text:
                time.sleep(2)
                break
            if 'Kernel panic' in text or vm.poll() is not None:
                break
            time.sleep(0.2)
        else:
            print('VM observation deadline reached', flush=True)
    finally:
        if vm.poll() is None:
            vm.kill()
        vm.wait(timeout=5)
text = log.read_text(errors='replace')
assert hashlib.sha256(disk.read_bytes()[: 133120 * 512]).hexdigest() == protected
result = {
    'stock_shell_entered': 'stock-shell-control-entering' in text,
    'diagnostic_startup_complete': 'diagnostic-startup-complete' in text,
    'panic': 'Kernel panic' in text,
    'read_only_root_fixture_unchanged': True,
    'scope': 'actual stock userspace on VM kernel, disposable files only',
    'case': args.case,
}
if args.case == 'held-script':
    assert (
        result['stock_shell_entered']
        and result['panic']
        and not result['diagnostic_startup_complete']
    )
    assert "umount: can't unmount /mnt/UDISK: Device or resource busy" in text
    result['busy_source_mount_reproduced'] = True
else:
    assert (
        result['stock_shell_entered']
        and result['diagnostic_startup_complete']
        and not result['panic']
    )
    fs = out / 'recovered-udisk.ext4'
    with disk.open('rb') as src, fs.open('wb') as dst:
        src.seek(133120 * 512)
        left = 256 * 1024 * 1024
        while left:
            chunk = src.read(min(left, 1024 * 1024))
            assert chunk
            dst.write(chunk)
            left -= len(chunk)
    recovery = subprocess.run(['e2fsck', '-fy', str(fs)], capture_output=True)
    assert recovery.returncode in (0, 1)
    recovered = out / 'recovered'
    recovered.mkdir()
    run(['debugfs', '-R', 'rdump /k2-unlocked-diagnostics ' + str(recovered), str(fs)])
    logs = recovered / 'k2-unlocked-diagnostics/boot-01'
    progress = (logs / 'progress.log').read_text()
    startup = (logs / 'startup.log').read_text()
    messages = (logs / 'kernel.log').read_text()
    assert all(
        marker in progress
        for marker in [
            'persistent-logging-started',
            'diagnostic-startup-complete',
            'kernel-reader-ready',
        ]
    )
    assert (
        'kernel-release-' in startup
        and 'diagnostic-init-entered' in startup
        and 'Linux version 6.' in messages
    )
    result['kernel_identity_and_logs_recovered_after_abrupt_stop'] = True
    if bootstrap_manifest.get('slot_logger_sha256'):
        assert 'slot-log-unavailable' in progress
        assert 'explicit B-tail boot flag required' in startup
        result['unarmed_slot_logger_invoked_and_refused'] = True
(out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result))
