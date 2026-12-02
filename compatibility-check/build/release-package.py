#!/usr/bin/env python3
"""Build reproducible setup-only kernel-test assets; never publishes a release."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import zipfile
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
FILES = ('kernel-test', 'kernel_test.py', 'WARNING.txt', 'baseline.py')


def read_shared_kernel(directory):
    manifest = json.loads((directory / 'manifest.json').read_text())
    name = manifest.get('boot_image', '')
    release = manifest.get('module_release', '')
    if (manifest.get('schema') != 1 or manifest.get('model') != 'shared' or
            manifest.get('profile') != 'standard' or manifest.get('contains_printer_identity') is not False or
            manifest.get('models') != ['k2-plus', 'k2-pro'] or not isinstance(release, str) or
            name != release + '.img' or
            not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+-k2unlocked-[0-9]+\.[0-9]+\.[0-9]+', release)):
        raise ValueError('Expected a shared, versioned K2 Plus and K2 Pro kernel build')
    with (directory / name).open('rb') as stream:
        data = stream.read(16 * 1024 * 1024 + 1)
    digest = hashlib.sha256(data).hexdigest()
    if (len(data) != 16 * 1024 * 1024 or not data.startswith(b'ANDROID!') or
            digest != manifest['files'].get(name)):
        raise ValueError('Shared boot image does not match the kernel manifest')
    return name, data, digest, release


def build(release, repository, output, *, kernel=None, trial_rootfs=None, qualification=None, recovery_url=None):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,95}', release):
        raise ValueError('Use an explicit release tag without slashes')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository):
        raise ValueError('Repository must be owner/name')
    if output.exists():
        raise ValueError('Use a fresh release output directory')
    contents = {name: (ROOT / 'runtime' / name).read_bytes() for name in FILES}
    manifest = {'schema': 1, 'tool': 'kernel-test', 'release': release, 'repository': repository,
                'workflow_qualified': False, 'trial_kind': 'kernel-only', 'warning_version': 3, 'recovery_wait_seconds': 180,
                'files': {name: hashlib.sha256(data).hexdigest() for name, data in contents.items()}}
    if kernel is not None:
        name, data, digest, kernel_release = read_shared_kernel(kernel)
        contents[name] = data
        manifest['files'][name] = digest
        manifest['kernel'] = {'filename': name, 'release': kernel_release, 'sha256': digest,
                              'models': ['k2-plus', 'k2-pro']}
    if trial_rootfs is not None:
        if kernel is None:
            raise ValueError('A trial rootfs requires its matching shared kernel')
        trial = json.loads((trial_rootfs / 'manifest.json').read_text())
        if (trial.get('schema') != 1 or trial.get('profile') != 'shared-compatibility' or
                trial.get('kernel_sha256') != digest or trial.get('kernel_release') != kernel_release):
            raise ValueError('Trial rootfs belongs to a different shared kernel')
        name = 'rootfs.squashfs'
        with (trial_rootfs / name).open('rb') as stream:
            rootfs = stream.read(32 * 1024 * 1024 + 1)
        actual = hashlib.sha256(rootfs).hexdigest()
        if (not 96 <= len(rootfs) <= 32 * 1024 * 1024 or not rootfs.startswith(b'hsqs') or
                trial['files'].get(name) != actual):
            raise ValueError('Trial rootfs differs from its manifest')
        contents[name] = rootfs
        manifest['files'][name] = actual
        manifest['trial_rootfs'] = name
        for helper in ('pair_storage.py', 'pair_transaction.py', 'shared_transaction.py'):
            data = (ROOT / 'runtime' / helper).read_bytes()
            contents[helper] = data
            manifest['files'][helper] = hashlib.sha256(data).hexdigest()
    if qualification is not None:
        url = urlparse(recovery_url or '')
        if trial_rootfs is None or url.scheme != 'https' or not url.netloc:
            raise ValueError('Qualified shared trials require a rootfs and reviewed HTTPS recovery guide')
        record = qualification.read_bytes()
        if len(record) > 16384:
            raise ValueError('Shared trial qualification exceeds its bound')
        verified = json.loads(record)
        models = verified.get('models')
        if (verified.get('schema') != 1 or not isinstance(models, dict) or
                set(models) != set(manifest['kernel']['models']) or
                not all(isinstance(entry, dict) and entry.get('recovery_verified') is True
                        for entry in models.values()) or
                verified.get('kernel_sha256') != digest or verified.get('rootfs_sha256') != actual):
            raise ValueError('Qualification does not match the selected shared trial')
        for helper in ('shared_workflow.py', 'workflow.py', 'WARNING-PAIRED.txt'):
            contents[helper] = (ROOT / 'runtime' / helper).read_bytes()
        contents['boot-selection.py'] = (ROOT.parent / 'platform/services/platform/boot-selection').read_bytes()
        contents['fw_env.config'] = b'/dev/mmcblk0p2 0x0 0x20000\n/dev/mmcblk0p3 0x0 0x20000\n'
        contents['shared-qualification.json'] = record
        manifest['files'] = {name: hashlib.sha256(data).hexdigest() for name, data in contents.items()}
        manifest.update(trial_kind='shared-kernel-rootfs', workflow_qualified=True, recovery_url=recovery_url)
    contents['release.json'] = (json.dumps(manifest, sort_keys=True, indent=2) + '\n').encode()
    output.mkdir(parents=True)
    archive = output / 'kernel-test.zip'
    with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for name, data in sorted(contents.items()):
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | (0o755 if name == 'kernel-test' else 0o644)) << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            bundle.writestr(entry, data)
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    (output / 'kernel-test.zip.sha256').write_text(checksum + '  kernel-test.zip\n')
    (output / 'kernel-test-install.py').write_bytes((ROOT / 'installer/install.py').read_bytes())
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release', required=True)
    parser.add_argument('--repository', default='carmanspb/k2-unlocked-platform')
    parser.add_argument('--kernel', type=Path, help='Include the immutable shared kernel artifacts directory')
    parser.add_argument('--trial-rootfs', type=Path, help='Include the matching read-only trial rootfs')
    parser.add_argument('--qualification', type=Path, help='Reviewed physical trial and recovery qualification')
    parser.add_argument('--recovery-url', help='Reviewed HTTPS recovery guide')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        build(args.release, args.repository, args.output, kernel=args.kernel, trial_rootfs=args.trial_rootfs,
              qualification=args.qualification, recovery_url=args.recovery_url)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, str(error) + '\n')
    print('Prepared installer, ZIP and checksum.')
    if args.qualification is None:
        print('Physical trial workflow qualification is pending.')


if __name__ == '__main__':
    main()
