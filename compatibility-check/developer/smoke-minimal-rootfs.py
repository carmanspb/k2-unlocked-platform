#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Boot the minimal rootfs and wireless modules in an ARM VM; no printer access."""
import argparse
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import subprocess
import socket
import time
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]

spec = importlib.util.spec_from_file_location('minimal_rootfs_common', (ROOT / 'compatibility-check/support/minimal-rootfs-common.py'))
common = importlib.util.module_from_spec(spec)
spec.loader.exec_module(common)
checked, root_filter = common.checked, common.root_filter
spec = importlib.util.spec_from_file_location('minimal_kernel_policy', ROOT / 'kernel/validate/minimal-kernel-profile.py')
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)

MARKERS = ('minimal-linux-base-ready', 'vm-root-read-only', 'vm-wireless-modules-loaded',
           'vm-signed-regulatory-db-passed', 'vm-minimal-checks-complete')
PROBE = '''#!/bin/sh
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cat /run/log/startup.log
if touch /vm-root-write-must-fail 2>/dev/null; then
    echo vm-root-unexpectedly-writable
    exit 1
fi
[ "$(blockdev --getro /dev/vda)" = 1 ]
echo vm-root-read-only
modprobe cfg80211
modprobe brcmfmac
modprobe brcmfmac-wcc
modprobe brcmfmac-cyw
modprobe brcmfmac-bca
echo vm-wireless-modules-loaded
# This VM has no radio. US is a synthetic database lookup, not a printer default.
iw reg set US
for attempt in 1 2 3 4 5 6 7 8 9 10; do
    iw reg get >/run/private/vm-regulatory.txt
    if grep -q '^country US:' /run/private/vm-regulatory.txt; then break; fi
    sleep 1
done
grep -q '^country US:' /run/private/vm-regulatory.txt
echo vm-signed-regulatory-db-passed
/usr/sbin/dropbear -V 2>&1
echo vm-minimal-checks-complete
VM_FINISH
'''



def digest_outside_log(path, begin, end):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for start, stop in ((0, begin), (end, path.stat().st_size)):
            stream.seek(start)
            remaining = stop - start
            while remaining:
                chunk = stream.read(min(128 * 1024, remaining))
                if not chunk:
                    raise ValueError('Truncated disposable VM disk')
                digest.update(chunk)
                remaining -= len(chunk)
    return digest.hexdigest()


def paired_disk(scratch, image, kernel, zimage, trial_case):
    def load(name, filename):
        spec = importlib.util.spec_from_file_location(name, (ROOT / filename))
        result = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(result)
        return result
    prepare = load('prepare_diagnostic', 'compatibility-check/support/prepare-diagnostic.py')
    slotlog = load('slot_log', 'compatibility-check/developer/slot-log.py')
    # Guard fixture only: QEMU boots raw zImage with its own root arguments.
    # This diagnostic-header image is not a physical paired-boot candidate.
    boot = prepare.boot_image(zimage.read_bytes(), (kernel / 'k2-plus.dtb').read_bytes(), 'k2-plus')
    if trial_case == 'valid':
        boot = slotlog.arm(boot, journal=True)
    disk = scratch / 'trial-disk.img'
    with disk.open('xb') as target:
        target.truncate(512 * 1024 * 1024)
    table = ('label: gpt\nstart=2048,size=2048,name=prefix\n'
             'start=4096,size=2048,name=env\nstart=6144,size=2048,name=env-redund\n'
             'start=8192,size=32768,name=bootA\nstart=40960,size=32768,name=bootB\n'
             'start=73728,size=8192,name=rootfsA\nstart=81920,size=614400,name=rootfsB\n')
    subprocess.run(['sfdisk', str(disk)], input=table.encode(), check=True, capture_output=True)
    with disk.open('r+b') as target:
        target.seek(40960 * 512)
        target.write(boot)
        target.seek(81920 * 512)
        with image.open('rb') as source:
            for chunk in iter(lambda: source.read(128 * 1024), b''):
                target.write(chunk)
    begin = 40960 * 512 + slotlog.OFFSET + slotlog.PAGE
    end = 40960 * 512 + slotlog.SLOT_SIZE
    return disk, begin, end, digest_outside_log(disk, begin, end), slotlog


def populate_test_rootfs(scratch, archive, rootfs, modules):
    tree = scratch / 'root'
    tree.mkdir()
    with tarfile.open(archive) as source:
        source.extractall(tree, filter=root_filter)
    if rootfs['profile'] == 'k2-minimal-trial':
        if rootfs.get('modules_sha256') != hashlib.sha256(modules.read_bytes()).hexdigest():
            raise ValueError('Assembled rootfs has different kernel modules')
    else:
        with tarfile.open(modules) as source:
            source.extractall(tree, filter='data')
    return tree


SSH_FINISH = """ifconfig eth0 10.0.2.15 netmask 255.255.255.0 up
printf 'qualified\\n' >/run/private/network-ready
mv /run/private/storage-ready /run/private/storage-ready.saved
if /usr/sbin/k2-minimal-init --ssh; then
    echo vm-ssh-storage-gate-incorrectly-accepted
    exit 1
fi
[ ! -e /run/private/ssh-home ]
mv /run/private/storage-ready.saved /run/private/storage-ready
echo vm-ssh-storage-gate-refused
if ! /usr/sbin/k2-minimal-init --ssh; then
    echo vm-ssh-startup-failed
    cat /run/log/startup.log /run/log/ssh.log /run/private/ssh-banner
    poweroff -f
fi
for attempt in $(seq 1 60); do
    if [ "$attempt" = 10 ]; then cat /run/log/ssh.log; fi
    if [ -f /run/private/vm-ssh-verified ]; then
        echo vm-authenticated-ssh-passed
        poweroff -f
    fi
    sleep 1
done
poweroff -f"""


def reserve_loopback_port():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    return port


def prepare_ssh_fixture(args, scratch, tree):
    ssh_env = wrong_password = None
    finish = 'poweroff -f'
    ssh_options = None
    port = None
    if args.ssh:
        if not args.qemu_user:
            raise ValueError('--ssh requires --qemu-user for ARM host-key conversion')
        client_key = scratch / 'client-key'
        host_key = scratch / 'host-key'
        for key in (client_key, host_key):
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '',
                            '-C', 'vm-test-only', '-f', str(key)], check=True)
        private = common.safe_target(tree, 'etc/k2-unlocked/private')
        private.mkdir(parents=True, mode=0o700)
        profile_spec = importlib.util.spec_from_file_location('vm_private_profile', ROOT / 'compatibility-check/developer/minimal-private-profile.py')
        profile_module = importlib.util.module_from_spec(profile_spec)
        profile_spec.loader.exec_module(profile_module)
        password = 'synthetic-vm-password'
        (private / 'ssh_password_hash').write_bytes(profile_module.password_hash(password))
        (private / 'ssh_password_hash').chmod(0o600)
        password_file = scratch / 'ssh-password'
        password_file.write_text(password + '\n')
        wrong_password = scratch / 'wrong-password'
        wrong_password.write_text('synthetic-wrong-password\n')
        askpass = scratch / 'ssh-askpass'
        askpass.write_text('#!/bin/sh\nexec cat "$K2_VM_SSH_PASSWORD_FILE"\n')
        askpass.chmod(0o700)
        ssh_env = dict(os.environ, SSH_ASKPASS=str(askpass), SSH_ASKPASS_REQUIRE='force',
                       DISPLAY='k2-vm-test', K2_VM_SSH_PASSWORD_FILE=str(password_file))
        # dropbearconvert is a separate ELF, not the multicall server.
        subprocess.run([str(args.qemu_user.resolve()), '-L', str(tree),
                        str(tree / 'usr/bin/dropbearconvert'), 'openssh', 'dropbear',
                        str(host_key), str(private / 'ssh_host_ed25519_key')], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        (private / 'ssh_host_ed25519_key').chmod(0o600)
        port = reserve_loopback_port()
        known = scratch / 'known_hosts'
        known.write_text('[127.0.0.1]:' + str(port) + ' ' +
                         ' '.join(host_key.with_suffix('.pub').read_text().split()[:2]) + '\n')
        ssh_options = ['ssh', '-F', '/dev/null', '-p', str(port),
                       '-o', 'IdentityAgent=none', '-o', 'IdentitiesOnly=yes',
                       '-o', 'BatchMode=no', '-o', 'PreferredAuthentications=password',
                       '-o', 'PubkeyAuthentication=no', '-o', 'NumberOfPasswordPrompts=1',
                       '-o', 'StrictHostKeyChecking=yes',
                       '-o', 'UserKnownHostsFile=' + str(known), '-o', 'ConnectTimeout=2',
                       '-i', str(client_key), 'root@127.0.0.1']
        finish = SSH_FINISH
    return finish, ssh_options, port, ssh_env, wrong_password


def install_probe(args, tree, finish, probe):
    if args.trial_return:
        if args.ssh:
            finish = finish.replace('poweroff -f',
                "echo vm-authenticated-ssh-passed >>/run/log/startup.log; "
                "touch /run/private/checks-complete; while :; do sleep 1; done")
        else:
            finish = 'while :; do sleep 1; done'
    probe.write_text(PROBE.replace('VM_FINISH', finish).replace('/dev/vda)', '/dev/vda7)' if args.trial_return else '/dev/vda)'))
    probe.chmod(0o755)
    inittab = common.safe_target(tree, 'etc/inittab')
    inittab.write_text(inittab.read_text() + '\n::once:/usr/sbin/k2-vm-checks\n')


def prepare_guest(args, scratch, tree, output, zimage, port):
    image = scratch / 'rootfs.squashfs'
    with (output / 'image-build.log').open('wb') as log:
        subprocess.run(['mksquashfs', str(tree), str(image), '-noappend', '-all-root', '-comp', 'gzip',
                        '-no-xattrs', '-no-progress', '-mkfs-time', '0', '-processors', '2'],
                       check=True, stdout=log, stderr=log)
    trial_disk = paired_disk(scratch, image, args.kernel, zimage, args.trial_case) if args.trial_return else None
    command = [str(args.qemu.resolve()), '-M', 'virt', '-cpu', 'cortex-a7', '-m', '512M',
               '-kernel', str(zimage.resolve()), '-append',
               ('console=ttyAMA0 root=/dev/vda7 rootfstype=squashfs ro init=/usr/sbin/k2-minimal-init panic=0 k2_slot_log=1 k2_kernel_test=1 k2_minimal_trial=1' if trial_disk else
                'console=ttyAMA0 root=/dev/vda rootfstype=squashfs ro init=/usr/sbin/k2-minimal-init panic=0'),
               '-drive', 'if=none,id=root,format=raw,' + ('file=' + str(trial_disk[0]) if trial_disk else 'readonly=on,file=' + str(image)),
               '-device', 'virtio-blk-device,drive=root', '-nographic', '-no-reboot']
    if args.ssh:
        command += ['-netdev', 'user,id=ssh,restrict=on,hostfwd=tcp:127.0.0.1:' + str(port) + '-:2222',
                    '-device', 'virtio-net-device,netdev=ssh']
    else:
        command += ['-nic', 'none']
    env = os.environ.copy()
    if args.qemu_library_path:
        env['LD_LIBRARY_PATH'] = str(args.qemu_library_path.resolve())
    return trial_disk, command, env


def verify_ssh_session(guest, ssh_options, output, ssh_env, wrong_password, release, rootfs):
    deadline = time.monotonic() + 60
    connected = False
    while time.monotonic() < deadline and guest.poll() is None:
        login = subprocess.run(ssh_options + ['test -f /run/log/startup.log'],
                               capture_output=True, timeout=5, env=ssh_env, start_new_session=True)
        (output / 'ssh-client.log').write_bytes(login.stderr)
        if login.returncode == 0:
            connected = True
            break
        time.sleep(1)
    if not connected:
        raise ValueError('VM authenticated SSH did not become ready')
    wrong_login = subprocess.run(ssh_options + ['true'], capture_output=True, timeout=5,
        env=dict(ssh_env, K2_VM_SSH_PASSWORD_FILE=str(wrong_password)), start_new_session=True)
    if wrong_login.returncode == 0 or b'Permission denied' not in wrong_login.stderr:
        raise ValueError('VM wrong-password rejection was not proven')
    wrong = [value.replace('PreferredAuthentications=password', 'PreferredAuthentications=publickey')
             .replace('PubkeyAuthentication=no', 'PubkeyAuthentication=yes')
             .replace('BatchMode=no', 'BatchMode=yes') for value in ssh_options]
    rejected = subprocess.run(wrong + ['true'], capture_output=True, timeout=5,
                              env=ssh_env, start_new_session=True)
    if (rejected.returncode == 0 or b'Permission denied' not in rejected.stderr or
            b'(password)' not in rejected.stderr):
        raise ValueError('VM public-key authentication disablement was not proven')
    subprocess.run(ssh_options + [
        f"test \"$(uname -r)\" = {release} && "
        "grep -q ' / squashfs ro' /proc/mounts && "
        "grep -q ' /run tmpfs rw' /proc/mounts && "
        "grep -q ' /root tmpfs rw' /proc/mounts && "
        "! grep -q ' /overlay ' /proc/mounts && "
        "! grep -q ' /mnt/UDISK ' /proc/mounts && " +
        ("timeout -k 1 10 /usr/sbin/k2-hardware-check --local && "
         "grep -q minimal-linux-hardware-checks-complete /run/log/hardware.log && "
         "grep -q uvc-camera-not-enumerated /run/log/hardware.log && "
         "grep -q framebuffer-unavailable /run/log/hardware.log && "
         "grep -q physical-touch-capabilities-unavailable /run/log/hardware.log && "
         "! grep -q uvc-private-frame-saved /run/log/hardware.log && "
         "echo vm-peripheral-refusal-paths-passed >/dev/console && "
         if rootfs.get('diagnostic_peripherals') is True else '') +
        "touch /run/private/vm-ssh-verified"],
        check=True, capture_output=True, timeout=5, env=ssh_env, start_new_session=True)


def run_guest_process(command, env, log, ssh_options, output, ssh_env, wrong_password, release, rootfs):
    with subprocess.Popen(command, env=env, stdout=log, stderr=log) as guest:
        try:
            if ssh_options:
                verify_ssh_session(guest, ssh_options, output, ssh_env, wrong_password, release, rootfs)
            completed = guest.wait(timeout=90) == 0
        finally:
            if guest.poll() is None:
                guest.kill()
                guest.wait()
    return completed


def run_guest(command, env, output, ssh_options, ssh_env, wrong_password, release, rootfs):
    failure = None
    with (output / 'console.log').open('wb') as log:
        try:
            completed = run_guest_process(command, env, log, ssh_options, output,
                                          ssh_env, wrong_password, release, rootfs)
        except (ValueError, subprocess.SubprocessError) as error:
            completed = False
            failure = type(error).__name__
    return completed, failure


def verify_result(args, output, rootfs, zimage, archive, modules, trial_disk, completed, failure):
    console = (output / 'console.log').read_text(errors='replace')
    checks = {marker: marker in console for marker in MARKERS}
    checks['kernel_root_guard'] = 'K2 minimal root policy accepted read-only external root' in console
    checks['unique_init_entry'] = 'minimal-linux-unique-init-entered' in console
    if args.ssh:
        checks['ssh_refused_before_storage_protection'] = 'vm-ssh-storage-gate-refused' in console
        checks['password_ssh_and_rejected_password_and_key'] = 'vm-authenticated-ssh-passed' in console
        if rootfs.get('diagnostic_peripherals') is True:
            checks['peripheral_absence_reported_without_false_success'] = 'vm-peripheral-refusal-paths-passed' in console
    if trial_disk:
        disk, begin, end, before, slotlog = trial_disk
        checks['only_qualified_log_window_changed'] = digest_outside_log(disk, begin, end) == before
        with disk.open('rb') as stream:
            stream.seek(40960 * 512)
            boot = stream.read(slotlog.SLOT_SIZE)
        try:
            early = slotlog.recover_record(boot)
            final = slotlog.recover_record(boot, final=True)
            (output / 'early.log').write_bytes(early)
            (output / 'final.log').write_bytes(final)
            checks['early_and_final_logs'] = b'minimal-linux-rootfs-entered' in early and b'minimal-linux-reboot-requested' in final
            marker = b'minimal-linux-return-after-checks' if args.ssh else b'minimal-linux-deadline-reached'
            checks['bounded_return_reason'] = marker in final
        except ValueError:
            checks['early_and_final_logs'] = False
        if args.trial_case == 'unarmed':
            checks['unarmed_logs_refused'] = not checks.pop('early_and_final_logs', False) and 'minimal-linux-final-log-unavailable' in console
            checks.pop('bounded_return_reason', None)
            with disk.open('rb') as stream:
                stream.seek(40960 * 512 + slotlog.OFFSET)
                checks['unarmed_log_window_unchanged'] = not any(stream.read(slotlog.WINDOW))
        checks['normal_reboot_requested'] = 'reboot: Restarting system' in console
    checks['no_kernel_fault'] = not any(word in console for word in ('Kernel panic', 'Oops:', 'BUG:'))
    result = {'schema': 1, 'status': 'passed' if completed and all(checks.values()) else 'failed',
              'checks': checks, 'vm_only': True, 'failure_type': failure,
              'kernel_sha256': hashlib.sha256(zimage.read_bytes()).hexdigest(),
              'rootfs_tar_sha256': hashlib.sha256(archive.read_bytes()).hexdigest(),
              'modules_sha256': hashlib.sha256(modules.read_bytes()).hexdigest(),
              'ssh_exercised': args.ssh, 'trial_return_exercised': args.trial_return, 'trial_case': args.trial_case,
              'scope': 'ARM VM rootfs/module/regulatory checks; optional SSH and bounded log/reboot paths. No physical Wi-Fi, board, boot-selector, stock-return or paired-restoration qualification.'}
    (output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    return 0 if result['status'] == 'passed' else 1


def check(args):
    if args.trial_case != 'valid' and (not args.trial_return or args.ssh):
        raise ValueError('Refusal cases require --trial-return without --ssh')
    output = args.output.resolve()
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    kernel = json.loads((args.kernel / 'manifest.json').read_text())
    rootfs = json.loads((args.rootfs / 'manifest.json').read_text())
    if kernel['profile'] != 'minimal-ssh' or rootfs['profile'] not in ('k2-minimal-ssh', 'k2-minimal-trial'):
        raise ValueError('Expected the matching minimal kernel/rootfs profiles')
    release = policy.manifest_kernel_release(kernel)
    if policy.manifest_kernel_release(rootfs) != release:
        raise ValueError('Rootfs startup expects a different kernel release; assemble it for this kernel first')
    if kernel['contains_printer_identity'] or rootfs['contains_printer_identity']:
        raise ValueError('Use generic, credential-free inputs for this VM test')
    if args.trial_return:
        checked(args.kernel, kernel, 'k2-plus.dtb')
    if args.trial_return and rootfs['profile'] != 'k2-minimal-trial':
        raise ValueError('--trial-return requires the assembled trial rootfs')
    zimage = checked(args.kernel, kernel, 'zImage')
    modules = checked(args.kernel, kernel, 'modules.tar')
    archive = checked(args.rootfs, rootfs, 'rootfs.tar', nested=True)
    with tempfile.TemporaryDirectory(prefix='k2-minimal-vm-', dir=output) as temporary:
        scratch = Path(temporary)
        tree = populate_test_rootfs(scratch, archive, rootfs, modules)
        probe = common.safe_target(tree, 'usr/sbin/k2-vm-checks')
        finish, ssh_options, port, ssh_env, wrong_password = prepare_ssh_fixture(args, scratch, tree)
        install_probe(args, tree, finish, probe)
        trial_disk, command, env = prepare_guest(args, scratch, tree, output, zimage, port)
        completed, failure = run_guest(command, env, output, ssh_options, ssh_env, wrong_password, release, rootfs)
        return verify_result(args, output, rootfs, zimage, archive, modules, trial_disk, completed, failure)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel', type=Path, required=True)
    parser.add_argument('--rootfs', type=Path, required=True)
    parser.add_argument('--qemu', type=Path, required=True)
    parser.add_argument('--qemu-library-path', type=Path)
    parser.add_argument('--trial-case', choices=('valid', 'unarmed'), default='valid')
    parser.add_argument('--trial-return', action='store_true')
    parser.add_argument('--ssh', action='store_true')
    parser.add_argument('--qemu-user', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        return check(args)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, tarfile.TarError) as error:
        parser.exit(1, 'Minimal VM check failed: ' + str(error) + '\n')


if __name__ == '__main__':
    raise SystemExit(main())
