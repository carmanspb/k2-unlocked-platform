"""Install a verified K2 image from the standalone RAM root."""
from contextlib import contextmanager
import glob
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import time
import zipfile

import firmware_probes
import firmware_validation as validation
import firmware_config
import firmware_network
import pair_storage
from pair_storage import require
import pair_transaction as transaction
from maintenance_screen import ProgressDisplay, defer_failure
from maintenance_storage import MaintenanceStorage

UDISK = Path('/dev/mmcblk0p14')
BLOCK = Path('/sys/class/block')
STAGE = Path('/mnt/UDISK/.k2-firmware-update')
BOOT = runpy.run_path(str(Path(__file__).with_name('boot-selection')))
SIZES = {'boot.img': 16 << 20, 'rootfs.ext4': 300 << 20}
screen = ProgressDisplay()


class UpdateLog:
    """Keep a short, durable support log independent of the disposable stage."""

    def __init__(self):
        self.reason = 'preflight'
        self.stream = None

    def start(self, mount, *, startup=False):
        try:
            path = mount / 'K2-upgrade.log'
            flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
            fd = os.open(path, flags, 0o600)
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
                os.close(fd)
                return
            self.stream = os.fdopen(fd, 'a', encoding='ascii')
            if startup:
                self.record('RAM PID1 started; RAM filesystems and UDISK block node available')
                self.record('UDISK identity verified and mounted')
            else:
                self.record('RAM updater started, UDISK verified')
            pair_storage.sync_directory(mount)
        except OSError:
            pass  # Logging must never interrupt a write or recovery.

    def record(self, event):
        if self.stream is None:
            return
        try:
            print(f'{time.monotonic():.2f}s {event}', file=self.stream, flush=True)
            os.fsync(self.stream.fileno())
        except OSError:
            self.close()

    def failure(self, error):
        # No exception text, command lines, device identifiers or configuration values.
        trace = error.__traceback__
        while trace and trace.tb_next:
            trace = trace.tb_next
        line = trace.tb_lineno if trace else 0
        where = Path(trace.tb_frame.f_code.co_filename).name if trace else 'unknown'
        self.record(f'Stopped: {type(error).__name__} at {where}:{line}, errno={getattr(error, "errno", None)}')

    def close(self):
        if self.stream is not None:
            try:
                self.stream.close()
            except OSError:
                pass
            self.stream = None


log = UpdateLog()


class Inventory:
    def paths(self, pattern):
        return [Path(name) for name in glob.glob(pattern)]

    def read(self, name, limit=4096):
        with open(name, 'rb') as stream:
            data = stream.read(limit + 1)
        require(len(data) <= limit, 'Oversized inventory')
        return data.decode().strip()


def udisk_device():
    # Linux can allocate extended device numbers beyond the first MMC minors.
    disk = BLOCK / 'mmcblk0'
    partition = BLOCK / UDISK.name
    require((disk / 'dev').read_text().strip() == '179:0' and
            partition.resolve(strict=True) == disk.resolve(strict=True) / UDISK.name and
            (partition / 'partition').read_text().strip() == '14', 'Wrong UDISK partition')
    labels = [line for line in (partition / 'uevent').read_text().splitlines() if line.startswith('PARTNAME=')]
    require(labels == ['PARTNAME=UDISK'], 'Wrong UDISK label')
    info = UDISK.lstat()
    require(stat.S_ISBLK(info.st_mode) and (partition / 'dev').read_text().strip() ==
            f'{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}', 'Wrong UDISK device')
    return info.st_rdev


def verify_udisk_mount(expected, *, startup=False):
    mount = STAGE.parent
    require(not mount.is_symlink() and mount.is_mount() and mount.stat().st_dev == expected,
            'Expected the UDISK mount')
    if startup:
        log.start(mount, startup=True)
    require(STAGE.lstat().st_dev == expected, 'Expected the firmware stage on UDISK')
    transaction.state_directory(STAGE)


def mount_udisk(*, startup=False):
    validation.console_marker('RAM UDISK identity check requested')
    expected = udisk_device()
    validation.console_marker('RAM UDISK block identity verified')
    mount = STAGE.parent
    require(not mount.is_symlink() and not mount.is_mount(), 'UDISK mountpoint already in use')
    validation.console_marker('RAM UDISK read-write mount requested')
    subprocess.run(['/bin/mount', '-t', 'ext4', '-o', 'rw,nosuid,nodev,noexec', UDISK, mount], check=True)
    validation.console_marker('RAM UDISK mount returned; verifying identity')
    verify_udisk_mount(expected, startup=startup)
    validation.console_marker('RAM UDISK mount and firmware stage verified')


def source_slot(arguments, digest):
    words = arguments.split()
    roots = [word for word in words if word.startswith('root=')]
    slots = {'root=/dev/mmcblk0p6': 'A', 'root=/dev/mmcblk0p7': 'B'}
    require(len(roots) == 1 and roots[0] in slots and words.count('k2_maintenance=1') == 1
            and [w for w in words if w.startswith('k2_archive=')] == ['k2_archive=' + digest],
            'Missing or ambiguous update origin')
    return slots[roots[0]]


def extract(stage, target):
    archive = stage / 'firmware.zip'
    descriptor = transaction.source_open(archive, archive.lstat().st_size, target['sha256'])
    with os.fdopen(descriptor, 'rb') as stream, zipfile.ZipFile(stream) as package:
        for name, size in SIZES.items():
            require(package.namelist().count(name) == 1 and package.getinfo(name).file_size == size,
                    'Unexpected firmware member')
            path = stage / name
            with package.open(name) as source, path.open('xb') as output:
                os.fchmod(output.fileno(), 0o600)
                shutil.copyfileobj(source, output, 128 << 10)
                output.flush()
                os.fsync(output.fileno())
            os.close(transaction.source_open(path, size, target['files'][name]))
    pair_storage.sync_directory(stage)


@contextmanager
def inspect_root(slot):
    minor = pair_storage.PAYLOADS['rootfs' + slot][0]
    device = Path('/dev/mmcblk0p' + str(minor))
    info = device.lstat()
    require(stat.S_ISBLK(info.st_mode) and info.st_rdev == os.makedev(179, minor), 'Wrong root device')
    with device.open('rb') as stream:
        squash = stream.read(4) == b'hsqs'
    mount = Path('/run/inspect')
    mount.mkdir(exist_ok=True)
    options = 'ro,nosuid,nodev,noexec' + ('' if squash else ',noload')
    subprocess.run(['/bin/mount', '-t', 'squashfs' if squash else 'ext4', '-o', options, device, mount],
                   check=True)
    try:
        yield mount
    finally:
        subprocess.run(['/bin/busybox', 'umount', mount], check=True)


def check_installation(slot, fallback, stage):
    with inspect_root(fallback) as root:
        for name in ('usr/bin/keybox', 'usr/bin/get_sn_mac.sh'):
            path = root / name
            require(path.resolve() == path and path.is_file(), 'Creality fallback not identified')
        require(not (root / 'base.squashfs').exists(), 'Ambiguous stock root')
    with inspect_root(slot) as root:
        for name in ('base.squashfs', 'writable.ext4'):
            require(stat.S_ISREG((root / name).lstat().st_mode), 'Expected a K2 overlay slot')
    require(shutil.disk_usage(stage).free > sum(SIZES.values()) + (32 << 20),
            'Insufficient space to extract firmware')


class TrialFlag:
    """Share the existing board checks and one-shot journal with boot cleanup."""
    def read_text(self):
        return BOOT['read_rtc_flag']()

    def bank(self):
        device = BOOT['RTC_FLAG'].parent
        BOOT['rtc_nvmem_flag'](device)
        paths = [p / 'nvmem' for p in device.glob('nvmem*') if p.name[5:].isdigit()]
        require(len(paths) == 1, 'Ambiguous RTC provider')
        return paths[0]

    def check(self):
        require(self.read_text() == '0x0', 'RTC request already armed')
        path = BOOT['RTC_FLAG']
        if not os.path.lexists(path):
            path = self.bank()
        os.close(os.open(path, os.O_WRONLY | os.O_NOFOLLOW))

    def write_text(self, value):
        require(value == 'bootloader\n', 'Unexpected boot request')
        self.check()
        if os.path.lexists(BOOT['RTC_FLAG']):
            BOOT['RTC_FLAG'].write_text(value)
            return
        fd = os.open(self.bank(), os.O_WRONLY | os.O_NOFOLLOW)
        try:
            require(os.pwrite(fd, (0x5f).to_bytes(4, 'little'), BOOT['RTC_FLAG_OFFSET']) == 4,
                    'Incomplete RTC write')
        finally:
            os.close(fd)


def defaults():
    BOOT['verify_devices']()
    env = BOOT['environment']()
    require(env.get('boot_fastboot') == BOOT['STOCK_FASTBOOT'], 'Temporary boot route present')
    return BOOT['selected'](env)


def arm_trial(slot):
    state = BOOT['DEVELOPER_STATE']
    env = BOOT['environment']()
    def journal(intent):
        record = BOOT['developer_intent'](intent, env, '', BOOT['CONFIG'])
        transaction.save(state, 'boot-intent.json', record)
    BOOT['arm_one_shot'](slot, 'developer', '', journal, stock_run=True, expected_environment=env,
                         flag=TrialFlag())


def install(storage, stage, target, slot, original, select, trial):
    fallback = 'B' if slot == 'A' else 'A'
    payloads = {name: {'size': size, 'sha256': target['files'][name]} for name, size in SIZES.items()}
    storage.check_targets(slot, fallback, payloads)
    require(storage.default_slot() == original, 'Boot selection changed')
    log.reason = 'config-backup'
    saved = firmware_config.backup(stage.parent)
    firmware_config.preflight(stage.parent, saved)
    log.record('Configuration backup verified')
    log.reason = 'calibration'
    settings = firmware_config.merge_settings(stage.parent, saved, target['model'])
    log.record('Saved printer settings merged' if settings else 'No saved printer settings to merge')
    transaction.save(stage, 'pending.json', {'slot': slot, 'default': original,
                                            'assembly': target['assembly'], 'kernel': target['kernel']})
    log.reason = 'select-fallback'
    select(fallback)
    log.record('Checking Creality selection')
    require(storage.default_slot() == fallback, 'Creality fallback did not verify')
    for name in ('rootfs.ext4', 'boot.img'):
        log.reason = 'write-rootfs' if name == 'rootfs.ext4' else 'write-boot'
        log.record(f'Writing {name}')
        storage.write_and_verify(slot, name, stage / name, payloads[name],
                                 observe=lambda phase, done, total: screen.transfer(name, phase, done, total))
        log.record(f'{name} readback verified')
    log.reason = 'select-fallback'
    screen.update('verifying')
    require(storage.default_slot() == fallback, 'Fallback changed after readback')
    log.reason = 'config-reset'
    firmware_config.reset(stage.parent, saved, settings)
    log.record('Configuration reset complete')
    log.reason = 'arm-trial'
    transaction.save(stage, 'verified.json', {'assembly': target['assembly']})
    trial(slot)
    log.record(f'One-time boot armed for {slot}, awaiting confirmation')


def main():
    validation.console_marker('RAM installer Python entered')
    screen.update('checking')
    require(os.getpid() == 1 or os.getppid() == 1, 'Expected installer init')
    validation.console_marker('RAM installer checking candidate and source identity')
    system = Inventory()
    target = json.loads(Path('/target.json').read_bytes())
    slot = source_slot(system.read('/proc/cmdline'), target['sha256'])
    fallback = 'B' if slot == 'A' else 'A'
    require(os.uname().release == target['kernel'], 'Unexpected candidate kernel')
    compatible = Path('/proc/device-tree/compatible').read_bytes().split(b'\0')
    models = [name for name, tag in [('k2-plus', b'creality,k2plus'), ('k2-pro', b'creality,k2pro')]
              if tag in compatible]
    require(len(models) == 1 and models[0] in target['models'], 'Unsupported model')
    target['model'] = models[0]
    validation.console_marker('RAM candidate and source identity verified')
    mount_udisk(startup=True)
    log.record('RAM updater started, UDISK verified; firmware stage available')
    report = validation.resume(STAGE.parent, system.read('/proc/cmdline'))
    report['checks']['Candidate kernel'] = target['kernel']
    report['checks']['Printer model'] = target['model']
    validation.save(STAGE.parent, report, 'Candidate started, checking storage and display')
    network = firmware_network.start(log)
    try:
        validate_and_install(system, target, slot, fallback, report)
    except Exception:
        if report['status'] != 'Blocked before installation':
            report['checks'][log.reason] = 'failed'
            validation.save(STAGE.parent, report, 'Update interrupted. Check K2-upgrade.log')
        raise
    firmware_network.stop(network, log)
    screen.finish('restarting')


def validate_storage(system, slot, fallback):
    log.record(f'Checking display and boot settings for slot {slot}')
    display = Path('/dev/fb0').stat()
    require(stat.S_ISCHR(display.st_mode) and display.st_rdev == os.makedev(29, 0), 'Display unavailable')
    state = BOOT['DEVELOPER_STATE']
    state.mkdir(mode=0o700, exist_ok=True)
    transaction.state_directory(state)
    require(not os.path.lexists(state / 'boot-intent.json'), 'Pending trial')
    original = defaults()
    log.record(f'Original default {original}, recovery slot {fallback}')
    TrialFlag().check()
    storage = MaintenanceStorage(system, {}, slot, defaults)
    storage.expected_partitions = storage.inventory()
    labels = pair_storage.validate_partition_map(storage.expected_partitions)
    require(labels.get('UDISK') == 'mmcblk0p14', 'Wrong UDISK partition')
    storage.check_targets(slot, fallback, {name: {'size': size} for name, size in SIZES.items()})
    env = dict(BOOT['environment'](), boot_partition='boot' + fallback, root_partition='rootfs' + fallback)
    route = BOOT['one_shot_route'](env, slot, 'developer', '', stock_run=True)
    BOOT['validate_stock_route'](route)
    BOOT['boot_device_identity'](BOOT['CONFIG'])
    check_installation(slot, fallback, STAGE)
    return storage, original


def validate_and_install(system, target, slot, fallback, report):
    storage, original = validate_storage(system, slot, fallback)
    report['checks']['Storage and fallback identity'] = 'passed'
    log.reason = 'hardware'
    firmware_probes.validate(report, STAGE.parent, target['model'])
    screen.update('preparing')
    log.reason = 'preflight'
    log.record('Both slots identified, extracting firmware')
    extract(STAGE, target)
    report['checks']['Firmware contents'] = 'passed'
    validation.save(STAGE.parent, report, 'Checks complete, installation in progress')
    log.record('Payloads verified, preparing configuration backup')
    install(storage, STAGE, target, slot, original, BOOT['promote'], arm_trial)
    try:
        validation.save(STAGE.parent, report, 'Firmware written and verified, first boot pending')
    except OSError:
        log.record('Could not save final report')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        validation.console_marker('RAM installer stopped: ' + validation.failure_class(error))
        log.failure(error)
        report = '/mnt/UDISK/K2-upgrade.log' if log.stream else None
        if not screen.finish('failed', reason=log.reason, report=report):
            defer_failure(log.reason, report)
        raise
    finally:
        screen.finish()
        log.close()
