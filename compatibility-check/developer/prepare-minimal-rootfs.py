#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Assemble a module-complete trial rootfs locally; never deploys to a printer."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


common = module('minimal_rootfs_common', 'compatibility-check/support/minimal-rootfs-common.py')
prepare = module('prepare_diagnostic', 'compatibility-check/support/prepare-diagnostic.py')
private_profile = module('minimal_private_profile', 'compatibility-check/developer/minimal-private-profile.py')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bind_kernel_release(script, release):
    legacy_release = b'6.18.66-k2-unlocked-minimal'
    if script.count(legacy_release) != 1:
        raise ValueError('Expected exactly one kernel release guard in the startup script')
    return script.replace(legacy_release, release.encode('ascii'))


def populate_base(tree, archive, args, output, init_name, release):
    with tarfile.open(archive) as source:
        source.extractall(tree, filter=common.root_filter)
    if any(path.name == 'authorized_keys' or (path.name.startswith('ssh_host_') and path.name.endswith('_key'))
           for path in tree.rglob('*')) or (tree / 'etc/k2-unlocked/private').exists():
        raise ValueError('Generic assembly refuses private SSH provisioning')
    with tarfile.open(args.kernel / 'modules.tar') as source:
        source.extractall(tree, filter='data')
    init = common.safe_target(tree, 'usr/sbin/k2-minimal-init')
    if sha(init) != sha(ROOT / init_name):
        raise ValueError('Base rootfs startup script differs from its manifest')
    init.write_bytes(bind_kernel_release(init.read_bytes(), release))
    logger = common.safe_target(tree, 'usr/sbin/k2-slotlog')
    command = [args.cc, '-static', '-O2', '-std=c11', '-Wall', '-Wextra', '-Werror',
               '-ffile-prefix-map=' + str(ROOT) + '=.', '-o', str(logger),
               str(ROOT / 'compatibility-check/runtime/diagnostic/slotlog.c')]
    with (output / 'compile.log').open('wb') as log:
        subprocess.run(command, check=True, stdout=log, stderr=log,
                       env=dict(os.environ, SOURCE_DATE_EPOCH='0', LC_ALL='C', TZ='UTC'))
    prepare.check_slot_logger(logger.read_bytes())


def install_peripherals(tree, args, output, release):
    screen = module('screen_assets', 'compatibility-check/support/screen-assets.py')
    screen.install(tree, common)
    helper = common.safe_target(tree, 'usr/sbin/k2-peripherals')
    command = [args.cc, '-static', '-O2', '-std=c11', '-Wall', '-Wextra', '-Werror',
               '-ffile-prefix-map=' + str(ROOT) + '=.', '-o', str(helper),
               str(ROOT / 'compatibility-check/runtime/diagnostic/peripherals.c')]
    with (output / 'peripheral-compile.log').open('wb') as log:
        subprocess.run(command, check=True, stdout=log, stderr=log)
    prepare.check_static_arm(helper.read_bytes())
    for source, name in (('hardware-check', 'k2-hardware-check'), ('ethernet-check', 'k2-ethernet-check'),
                         ('screen-status', 'k2-screen-status')):
        script = common.safe_target(tree, 'usr/sbin/' + name)
        data = (ROOT / 'compatibility-check/runtime/minimal-linux' / source).read_bytes()
        script.write_bytes(data if source == 'ethernet-check' else bind_kernel_release(data, release))
        script.chmod(0o755)
    marker = common.safe_target(tree, 'etc/k2-unlocked/peripheral-batch')
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text('guarded-peripheral-batch-v1\n')
    inittab = common.safe_target(tree, 'etc/inittab')
    inittab.write_text(inittab.read_text() + '\n::once:/usr/sbin/k2-hardware-check --boot-display\n')
    return screen


def install_trial_helpers(tree, release, private_files, private_profile):
    trial = common.safe_target(tree, 'usr/sbin/k2-minimal-trial')
    trial.write_bytes(bind_kernel_release((ROOT / 'compatibility-check/runtime/minimal-linux/trial').read_bytes(), release))
    trial.chmod(0o755)
    for source, name in (('network', 'k2-minimal-network'), ('dhcp', 'k2-minimal-dhcp')):
        target = common.safe_target(tree, 'usr/sbin/' + name)
        data = (ROOT / 'compatibility-check/runtime/minimal-linux' / source).read_bytes()
        target.write_bytes(bind_kernel_release(data, release))
        target.chmod(0o755)
    if private_files is not None:
        destination = common.safe_target(tree, 'etc/k2-unlocked/private')
        destination.mkdir(mode=0o700, parents=True)
        for name, data in private_files.items():
            if name in (private_profile.wireless.FIRMWARE, private_profile.wireless.NVRAM):
                target = common.safe_target(tree, 'lib/firmware/brcm/' + name)
                target.parent.mkdir(parents=True, exist_ok=True)
            else:
                target = destination / name
            target.write_bytes(data)
            target.chmod(0o600)


def export_trial_rootfs(tree, output, scratch):
    pseudo = scratch / 'pseudo.txt'
    pseudo.write_text('dev/console c 0600 0 0 5 1\n')
    with (output / 'image-build.log').open('wb') as log:
        subprocess.run(['mksquashfs', str(tree), str(output / 'rootfs.squashfs'), '-noappend',
                        '-all-root', '-comp', 'gzip', '-no-xattrs', '-no-progress',
                        '-mkfs-time', '0', '-all-time', '0', '-processors', '2', '-pf', str(pseudo)],
                       check=True, stdout=log, stderr=log)
    if (output / 'rootfs.squashfs').stat().st_size > 300 * 1024 * 1024:
        raise ValueError('Rootfs exceeds the existing rootfs slot')
    with tarfile.open(output / 'rootfs.tar', 'w', format=tarfile.PAX_FORMAT) as target:
        for path in sorted(tree.rglob('*')):
            info = target.gettarinfo(str(path), path.relative_to(tree).as_posix())
            info.uid = info.gid = info.mtime = 0
            info.uname = info.gname = ''
            info.pax_headers = {}
            if info.isfile():
                with path.open('rb') as stream:
                    target.addfile(info, stream)
            else:
                target.addfile(info)
        console = tarfile.TarInfo('dev/console')
        console.type, console.mode, console.devmajor, console.devminor = tarfile.CHRTYPE, 0o600, 5, 1
        target.addfile(console)


def write_manifest(args, output, archive, private, peripherals, screen, compiler, release):
    result = {'schema': 1, 'profile': 'k2-minimal-trial', 'contains_printer_identity': private is not None,
              'diagnostic_peripherals': peripherals,
              'screen_asset_inputs': {name: sha(ROOT / name) for name in screen.INPUTS} if peripherals else None,
              'peripheral_source_sha256': sha(ROOT / 'compatibility-check/runtime/diagnostic/peripherals.c') if peripherals else None,
              'hardware_check_source_sha256': sha(ROOT / 'compatibility-check/runtime/minimal-linux/hardware-check') if peripherals else None,
              'ethernet_check_source_sha256': sha(ROOT / 'compatibility-check/runtime/minimal-linux/ethernet-check') if peripherals else None,
              'contains_credentials': private is not None, 'distributable': private is None,
              'private_profile_sha256': sha(private / 'manifest.json') if private is not None else None,
              'installable': False, 'hardware_qualified': False, 'compiler': compiler,
              'module_release': release, 'kernel_sha256': sha(args.kernel / 'zImage'), 'modules_sha256': sha(args.kernel / 'modules.tar'),
              'base_rootfs_sha256': sha(archive), 'slot_logger_source_sha256': sha(ROOT / 'compatibility-check/runtime/diagnostic/slotlog.c'),
              'trial_source_sha256': sha(ROOT / 'compatibility-check/runtime/minimal-linux/trial'),
              'network_source_sha256': sha(ROOT / 'compatibility-check/runtime/minimal-linux/network'),
              'dhcp_source_sha256': sha(ROOT / 'compatibility-check/runtime/minimal-linux/dhcp'),
              'builder_source_sha256': sha(Path(__file__)),
              'extraction_source_sha256': sha(ROOT / 'compatibility-check/support/minimal-rootfs-common.py'),
              'artifacts': {name: {'sha256': sha(output / name), 'bytes': (output / name).stat().st_size}
                            for name in ('rootfs.tar', 'rootfs.squashfs')},
              'scope': 'Module-complete rootfs with bounded B-tail logs/return; private inputs are non-distributable. Paired installation and hardware qualification remain separate.'}
    (output / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n')
    print('Prepared local minimal trial rootfs; installation remains blocked.')


def build(args):
    km = json.loads((args.kernel / 'manifest.json').read_text())
    rm = json.loads((args.rootfs / 'manifest.json').read_text())
    if km.get('profile') != 'minimal-ssh' or rm.get('profile') != 'k2-minimal-ssh':
        raise ValueError('Expected the matching generic minimal kernel and Buildroot rootfs')
    if km.get('contains_printer_identity') is not False or rm.get('contains_printer_identity') is not False:
        raise ValueError('Generic assembly refuses private identity inputs')
    private = getattr(args, 'private_profile', None)
    private_files = None
    if private is not None:
        private_profile.private_output(args.output)
        private_files = private_profile.load(private)
    for name in ('zImage', 'kernel.config', 'modules.tar'):
        common.checked(args.kernel, km, name)
    policy = module('minimal_kernel_profile', 'kernel/validate/minimal-kernel-profile.py')
    config = (args.kernel / 'kernel.config').read_text()
    release = policy.manifest_kernel_release(km)
    policy.check_config(config, prepare, release.removeprefix(km['linux']))
    peripherals = policy.peripheral_enabled(config)
    if km.get('diagnostic_peripherals', False) is not peripherals:
        raise ValueError('Kernel peripheral metadata differs from its configuration')
    archive = common.checked(args.rootfs, rm, 'rootfs.tar', nested=True)
    init_name = 'platform/rootfs/profiles/kernel-test/overlay/usr/sbin/k2-minimal-init'
    if rm.get('inputs', {}).get(init_name) != sha(ROOT / init_name):
        raise ValueError('Rebuild the base rootfs: startup source changed')
    compiler = {key: subprocess.check_output([args.cc] + options, timeout=10).decode().strip()
                for key, options in {'version': ['-dumpfullversion', '-dumpversion'], 'target': ['-dumpmachine']}.items()}
    if compiler != {'version': '13.3.0', 'target': 'arm-buildroot-linux-musleabihf'}:
        raise ValueError('Use the pinned Buildroot Bootlin ARM musl GCC 13.3.0 toolchain')
    output = args.output.resolve()
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='assemble-', dir=output) as temporary:
        scratch = Path(temporary)
        tree = scratch / 'root'
        tree.mkdir()
        populate_base(tree, archive, args, output, init_name, release)
        screen = install_peripherals(tree, args, output, release) if peripherals else None
        install_trial_helpers(tree, release, private_files, private_profile if private_files is not None else None)
        export_trial_rootfs(tree, output, scratch)
        write_manifest(args, output, archive, private, peripherals, screen, compiler, release)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kernel', type=Path, required=True)
    parser.add_argument('--rootfs', type=Path, required=True)
    parser.add_argument('--cc', required=True, help='arm-linux-gcc from the pinned rootfs Buildroot output')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--private-profile', type=Path, help='Explicit private Wi-Fi/SSH inputs; output must remain outside Git')
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, tarfile.TarError) as error:
        parser.exit(1, 'Minimal trial assembly failed: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
