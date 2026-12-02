#!/usr/bin/env python3
"""Build a restricted read-only compatibility rootfs for the shared kernel."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
APPLETS = ('cat', 'dmesg', 'grep', 'head', 'mount', 'reboot', 'sh', 'sleep', 'timeout', 'tr', 'uname')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def build(kernel, userspace, output, cc='arm-linux-gnueabihf-gcc'):
    release_builder = runpy.run_path(str(HERE / 'release-package.py'))
    _, _, kernel_digest, release = release_builder['read_shared_kernel'](kernel)
    kernel_manifest = json.loads((kernel / 'manifest.json').read_text())
    manifest = json.loads((userspace / 'manifest.json').read_text())
    prepare = runpy.run_path(str(HERE / 'prepare-diagnostic.py'))
    if manifest.get('contains_printer_identity') is not False or not set(APPLETS) <= set(manifest['applets']):
        raise ValueError('Use the generic diagnostic BusyBox with the required applets')
    busybox = prepare['checked_file'](userspace, manifest, 'busybox')
    prepare['check_static_arm'](busybox)
    modules = kernel / 'modules.tar'
    if digest(modules) != kernel_manifest['files']['modules.tar']:
        raise ValueError('Module archive differs from the shared kernel manifest')
    init = HERE.parent / 'runtime/shared-trial/init'
    output.mkdir(parents=True, exist_ok=False)
    image = output / 'rootfs.squashfs'
    logger = HERE.parent / 'runtime/diagnostic/persist.c'
    with tempfile.TemporaryDirectory(prefix='shared-trial-') as temporary:
        tree = Path(temporary)
        for directory in ('bin', 'dev', 'etc', 'persist', 'proc', 'run', 'sbin', 'sys'):
            (tree / directory).mkdir()
        (tree / 'bin/busybox').write_bytes(busybox)
        (tree / 'bin/busybox').chmod(0o755)
        for applet in APPLETS:
            (tree / 'bin' / applet).symlink_to('busybox')
        (tree / 'etc/kernel-release').write_text(release + '\n')
        (tree / 'sbin/init').write_bytes(init.read_bytes())
        (tree / 'sbin/init').chmod(0o755)
        logger_binary = tree / 'bin/k2-persist'
        subprocess.run([cc, '-static', '-O2', '-s', '-o', str(logger_binary), str(logger)], check=True)
        prepare['check_static_arm'](logger_binary.read_bytes())
        with tarfile.open(modules) as archive:
            archive.extractall(tree, filter='data')
        if not (tree / 'lib/modules' / release / 'modules.dep').is_file():
            raise ValueError('Missing module dependency metadata for the shared kernel')
        subprocess.run(['mksquashfs', str(tree), str(image), '-noappend', '-all-root',
                        '-no-xattrs', '-no-progress', '-comp', 'gzip', '-processors', '2',
                        '-mkfs-time', '0', '-all-time', '0'], check=True)
    record = {'schema': 1, 'profile': 'shared-compatibility', 'kernel_release': release,
              'kernel_sha256': kernel_digest, 'modules_sha256': digest(modules),
              'init_sha256': digest(init), 'logger_source_sha256': digest(logger), 'busybox_sha256': manifest['files']['busybox'],
              'files': {'rootfs.squashfs': digest(image)}}
    (output / 'manifest.json').write_text(json.dumps(record, indent=2) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('kernel', 'userspace', 'output'):
        parser.add_argument('--' + option, required=True, type=Path)
    parser.add_argument('--cc', default='arm-linux-gnueabihf-gcc')
    args = parser.parse_args()
    try:
        build(args.kernel, args.userspace, args.output, args.cc)
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'Trial rootfs build failed: {error}\n')
