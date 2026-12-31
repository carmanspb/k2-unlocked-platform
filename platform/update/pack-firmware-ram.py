#!/usr/bin/env python3
"""Build the standalone installer bound to one assembled firmware ZIP."""
import argparse
import gzip
import hashlib
import io
import json
import subprocess
from pathlib import Path
import runpy
import stat
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
SHARED = HERE.parents[1] / 'shared'
PACK = runpy.run_path(str(HERE / 'pack-maintenance-initramfs.py'))


TRIAL = HERE.parents[1] / 'compatibility-check/runtime'
COMMON = [HERE / 'firmware_validation.py', SHARED / 'baseline.py', SHARED / 'device_tree.py']


def launcher():
    # The installed service extracts just the first CPIO member and runs python3 -IB.
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as app:
        for path in [HERE / 'firmware_handoff.py', *COMMON]:
            name = '__main__.py' if path.name == 'firmware_handoff.py' else path.name
            info = zipfile.ZipInfo(name)
            app.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    if output.tell() > 65536:
        raise ValueError('Handoff exceeds installed launcher limit')
    return output.getvalue()


def probe_script():
    source = (TRIAL / 'shared-trial/init').read_text()
    chunks = []
    for name in ('touchscreen_found', 'chamber_check'):
        start = source.index(name + '() (\n')
        chunks.append(source[start:source.index('\n)\n', start) + 3])
    return (''.join(chunks) + """
case "$1" in
    touch) touchscreen_found && echo found ;;
    k2-plus|k2-pro) expected=$1; chamber_check ;;
    *) exit 1 ;;
esac
""").encode()


def diagnostic_entries():
    for path in [*COMMON, HERE / 'firmware_probes.py', TRIAL / 'shared_transaction.py',
                 TRIAL / 'progress_display.py']:
        yield ('installer/' + path.name, stat.S_IFREG | 0o644, path.read_bytes(), 0, 0)
    yield ('installer/probes', stat.S_IFREG | 0o644, probe_script(), 0, 0)
    yield ('bin/timeout', stat.S_IFLNK | 0o777, b'busybox', 0, 0)
    with tempfile.TemporaryDirectory() as work:
        binary = Path(work) / 'k2-splash'
        subprocess.run(['arm-linux-gnueabihf-gcc', '-static', '-O2', '-s', '-DK2_SPLASH_ONLY',
                        '-o', binary, TRIAL / 'diagnostic/peripherals.c'], check=True)
        yield ('bin/k2-splash', stat.S_IFREG | 0o755, binary.read_bytes(), 0, 0)


def firmware_info(archive):
    with zipfile.ZipFile(archive) as source:
        manifest = json.loads(source.read('manifest.json'))
        if (manifest['profile'] != 'firmware' or manifest['layout'] != 'squashfs-overlay'
                or manifest['schema'] != 1 or set(manifest['files']) != {'boot.img', 'rootfs.ext4'}):
            raise ValueError('Expected an assembled K2 firmware ZIP')
        for name, size in [('boot.img', 16 << 20), ('rootfs.ext4', 300 << 20)]:
            if source.namelist().count(name) != 1 or source.getinfo(name).file_size != size:
                raise ValueError('Invalid slot member')
            with source.open(name) as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != manifest['files'][name]:
                    raise ValueError('Invalid slot digest')
    with archive.open('rb') as stream:
        return {'sha256': hashlib.file_digest(stream, 'sha256').hexdigest(),
                'kernel': manifest['kernel_release'], 'models': manifest['models'],
                'files': manifest['files'], 'assembly': manifest['assembly_inputs_sha256']}


def calibration_entries(rootfs):
    helper = (rootfs / 'usr/sbin/k2-application-settings').read_bytes()
    if not all(flag in helper for flag in (b'merge-settings', b'merge-template', b'cartographer.cfg or print-watch.cfg; also creality-bridge.cfg')):
        raise ValueError('Firmware requires a managed-settings-aware k2-application-settings')
    yield ('installer/settings', stat.S_IFREG | 0o755, helper, 0, 0)
    for profile in ('K2Plus.cfg', 'K2Pro.cfg', 'printer-overrides.cfg',
                    'cartographer-K2Plus.cfg', 'cartographer-K2Pro.cfg'):
        data = (rootfs / 'etc/k2-unlocked/defaults/klipper' / profile).read_bytes()
        if not data or len(data) > 8 << 20 or b'#*#' in data:
            raise ValueError('Invalid printer template')
        yield ('installer/' + profile, stat.S_IFREG | 0o644, data, 0, 0)
    data = (rootfs / 'etc/k2-unlocked/defaults/print-watch/print-watch.cfg').read_bytes()
    if not data or len(data) > 64 << 10 or b'#*#' in data:
        raise ValueError('Invalid Print Watch template')
    yield ('installer/print-watch.cfg', stat.S_IFREG | 0o644, data, 0, 0)
    data = (rootfs / 'etc/k2-unlocked/defaults/creality-bridge/creality-bridge.cfg').read_bytes()
    if not data or len(data) > 64 << 10 or b'#*#' in data:
        raise ValueError('Invalid Creality Bridge template')
    yield ('installer/creality-bridge.cfg', stat.S_IFREG | 0o644, data, 0, 0)


def pack(rootfs, archive, output):
    info = firmware_info(archive)
    with tempfile.TemporaryDirectory() as work:
        runtime = Path(work) / 'runtime'
        runpy.run_path(str(HERE / 'prepare-maintenance-runtime.py'))['prepare'](rootfs, runtime, firmware=True)
        required = {'bin/sh', 'bin/mount', 'usr/bin/python3', 'usr/bin/fw_printenv', 'usr/bin/fw_setenv'}
        entries = PACK['runtime_entries'](runtime, {}, required, True)
    entries.extend((name, stat.S_IFDIR | 0o755, b'', 0, 0)
                   for name in ('dev', 'proc', 'sys', 'run', 'tmp', 'mnt', 'mnt/UDISK', 'installer'))
    entries.append(('dev/console', stat.S_IFCHR | 0o600, b'', 5, 1))
    entries.append(('init', stat.S_IFREG | 0o755, (HERE / 'firmware-init').read_bytes(), 0, 0))
    entries.append(('target.json', stat.S_IFREG | 0o600, json.dumps(info, sort_keys=True).encode(), 0, 0))
    for path in [HERE / item for item in ('firmware_ram.py', 'firmware_config.py', 'firmware_network.py',
                                          'maintenance_storage.py', 'maintenance_screen.py', 'boot-selection')] + [
            SHARED / 'pair_transaction.py', SHARED / 'pair_storage.py']:
        entries.append(('installer/' + path.name, stat.S_IFREG | 0o644, path.read_bytes(), 0, 0))
    for name, artwork in PACK['artwork_files']().items():
        entries.append(('installer/' + name, stat.S_IFREG | 0o644, artwork.read_bytes(), 0, 0))
    entries.extend(calibration_entries(rootfs))
    entries.extend(diagnostic_entries())
    # The installed launcher reads just this first member after signature verification.
    first = ('handoff.py', stat.S_IFREG | 0o600, launcher(), 0, 0)
    archive_data = gzip.compress(PACK['CPIO']([first, *sorted(entries)]), mtime=0)
    if len(archive_data) > 64 << 20:
        raise ValueError('Updater exceeds installed download limit')
    with output.open('xb') as stream:
        stream.write(archive_data)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('rootfs', 'archive', 'output'):
        parser.add_argument('--' + option, type=Path, required=True)
    pack(**vars(parser.parse_args()))
