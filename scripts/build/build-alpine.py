#!/usr/bin/env python3
"""Assemble the locked Alpine ARMv7 userspace locally; never contact a printer."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / 'rootfs/profiles/system/alpine.lock.json'
PYTHON_LOCK = ROOT / 'rootfs/profiles/system/python-inputs.lock.json'
RUNTIME_PREFIX = 'usr/lib/k2-unlocked'
# Stable IDs for image updates and distribution permission setup.
CONFIG_GROUP = 'k2-config'
CONFIG_GID = 415
APPLICATION_IDS = {'klipper': 410, 'moonraker': 411, 'touchscreen': 412,
                   'camera': 413, 'creality-bridge': 414}
PYTHON_PROBE = '''import ctypes,hashlib,io,json,sqlite3,ssl,struct,sys,sysconfig,threading,venv,zipfile
from zoneinfo import ZoneInfo
libraries = ('libgfortran.so.5', 'libjpeg.so.8', 'libopenblas.so.3', 'libsodium.so.26')
for library in libraries:
    ctypes.CDLL(library)
ZoneInfo('America/Detroit')
import numpy
from scipy.linalg import norm
from PIL import Image
import tornado.web, yaml, zeroconf
from typing_extensions import TypeIs
assert norm(numpy.asarray([3.0, 4.0], dtype=numpy.float64)) == 5.0
image=io.BytesIO()
Image.new('RGB',(1,1)).save(image,format='JPEG')
assert Image.open(image).size == (1,1)
assert yaml.safe_load('enabled: true') == {'enabled': True}
data=io.BytesIO()
with zipfile.ZipFile(data,'w',compression=zipfile.ZIP_DEFLATED) as archive:
    item=zipfile.ZipInfo('probe',(1980,1,1,0,0,0))
    item.compress_type=zipfile.ZIP_DEFLATED
    archive.writestr(item,'k2-platform')
with zipfile.ZipFile(data) as archive:
    assert archive.read('probe')==b'k2-platform'
with sqlite3.connect(':memory:') as database:
    assert database.execute('select 1').fetchone()==(1,)
completed=[]
worker=threading.Thread(target=lambda:completed.append(True))
worker.start();worker.join();assert completed==[True]
context=ssl.create_default_context()
assert context.verify_mode==ssl.CERT_REQUIRED and context.check_hostname
assert context.cert_store_stats()['x509_ca']>0
print(json.dumps({'version':'.'.join(map(str,sys.version_info[:3])),
                  'abi':sysconfig.get_config_var('SOABI'),'pointer_bytes':struct.calcsize('P'),
                  'gil_disabled':sysconfig.get_config_var('Py_GIL_DISABLED'),
                  'openssl':ssl.OPENSSL_VERSION,'zip_sqlite_threads_tls_checked':True,
                  'native_libraries_checked':libraries,'tzdata_checked':True,
                  'scientific_stack_checked':True,'moonraker_apks_checked':True}))
'''


UPDATE_BOOT_SOURCES = (
    ROOT / 'tools/update/update_boot.py',
    ROOT / 'tools/update/update_prepare.py',
    ROOT / 'tools/update/update_report.py',
    ROOT / 'tools/update/update_release.py',
    ROOT / 'tools/update/update_socket.py',
    ROOT / 'tools/update/update_download.py',
    ROOT / 'tools/update/maintenance_storage.py',
    ROOT / 'tools/kernel-test/runtime/pair_storage.py',
    ROOT / 'tools/kernel-test/runtime/pair_transaction.py',
)


def source_inputs():
    paths = [Path(__file__).resolve(), Path(__file__).with_name('runtime_python.py'), LOCK, PYTHON_LOCK,
             PYTHON_LOCK.with_name('python-build-apks.lock.json'),
             ROOT / 'rootfs/profiles/system/native/state-check.c',
             ROOT / 'services/platform/ssh-prepare', ROOT / 'services/platform/storage-prepare',
             ROOT / 'services/platform/boot-splash', ROOT / 'services/platform/provision-settings',
             ROOT / 'services/platform/boot-confirm', ROOT / 'services/platform/trial_confirmation.py',
             ROOT / 'services/platform/moonraker_local.py',
             ROOT / 'services/platform/boot-selection', ROOT / 'services/platform/firmware-update',
             *UPDATE_BOOT_SOURCES,
             ROOT / 'rootfs/profiles/system/assets/boot-splash.gif',
             *sorted((ROOT / 'services/openrc').glob('*'))]
    return {path.relative_to(ROOT).as_posix(): digest(path) for path in paths if path.is_file()}


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read_lock(path):
    lock = json.loads(path.read_text())
    if (lock.get('schema') != 1 or lock.get('distribution') != 'alpine' or
            lock.get('arch') != 'armv7' or not re.fullmatch(r'v3\.\d+', lock.get('branch', ''))):
        raise ValueError('Expected an Alpine ARMv7 package lock')
    names = set()
    for item in [lock['base'], *lock['packages']]:
        if (not re.fullmatch(r'[A-Za-z0-9_.+\-]+', item['file']) or
                not re.fullmatch(r'[0-9a-f]{64}', item['sha256']) or
                not item['url'].startswith('https://dl-cdn.alpinelinux.org/alpine/' + lock['branch'] + '/') or
                not item['url'].endswith('/' + item['file'])):
            raise ValueError('Invalid locked input')
    for item in lock['packages']:
        if item['arch'] not in ('armv7', 'noarch') or item['name'] in names:
            raise ValueError('Duplicate package or incompatible architecture')
        if item['file'] != item['name'] + '-' + item['version'] + '.apk':
            raise ValueError('Package filename differs from its identity')
        names.add(item['name'])
    if not set(lock['requested']) <= names:
        raise ValueError('Requested package missing from closure')
    if {'sudo', 'openssh', 'linux-lts', 'linux-virt', 'systemd', 'busybox-suid',
        'gcc', 'g++', 'build-base', 'python3-dev', 'py3-pip', 'py3-virtualenv'} & names:
        raise ValueError('Unexpected privileged package, init system or distribution kernel')
    return lock


def check_python_runtime(info, lock):
    version = next(item['version'].split('-r')[0] for item in lock['packages'] if item['name'] == 'python3')
    abi = 'cpython-' + ''.join(version.split('.')[:2]) + '-arm-linux-musleabihf'
    if (info.get('version') != version or info.get('abi') != abi or
            info.get('pointer_bytes') != 4 or info.get('gil_disabled') not in (None, 0) or
            info.get('zip_sqlite_threads_tls_checked') is not True):
        raise ValueError('Python runtime differs from the qualified ARMv7 ABI')


def cached(item, cache, fetch):
    path = cache / item['file']
    if path.is_symlink():
        raise ValueError('Cache input must not be a symlink')
    if not path.exists() and fetch:
        temporary = path.with_suffix(path.suffix + '.part')
        try:
            with urllib.request.urlopen(item['url'], timeout=60) as response, temporary.open('xb') as out:
                while chunk := response.read(1024 * 1024):
                    out.write(chunk)
            if digest(temporary) != item['sha256']:
                raise ValueError('Downloaded input checksum mismatch')
            temporary.rename(path)
        finally:
            temporary.unlink(missing_ok=True)
    if not path.is_file() or digest(path) != item['sha256']:
        raise ValueError('Missing or checksum-mismatched input: ' + item['file'])
    return path


def extract_base(archive, target):
    with tarfile.open(archive) as source:
        for member in source:
            if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
                raise ValueError('Unexpected special file in base archive')
        # Alpine legitimately uses absolute target symlinks. tar_filter permits
        # those while rejecting member paths that escape through earlier links.
        source.extractall(target, filter=tarfile.tar_filter)


def guest_command(proot, qemu, target, cache, argv, extra_binds=()):
    # No host network configuration, sysfs, block devices or printer paths are bound.
    return [str(proot), '-0', '-r', str(target), '-q', str(qemu),
            '-b', '/dev/null', '-b', '/dev/urandom', '-b', '/dev/random',
            '-b', str(cache) + ':/packages',
            *(part for directory, mount in extra_binds for part in ('-b', str(directory) + ':' + mount)),
            '-w', '/', *argv]


def finish_base_bootstrap(proot, qemu, target, cache, packages, env):
    # The official container minirootfs can omit BusyBox's account-creation hook.
    # Re-adding the identical installed APK does not rerun that hook. Execute the
    # pinned package's own idempotent post-install script, rather than duplicating
    # Alpine's account allocation policy here.
    package = next(path for path in packages if re.fullmatch(r'busybox-[0-9].*\.apk', path.name))
    with tarfile.open(package) as archive:
        script = archive.extractfile('.post-install').read()
    subprocess.run(guest_command(proot, qemu, target, cache, ['/bin/sh', '-s']),
                   input=script, env=env, check=True, timeout=30)


def application_account_entries():
    return {
        'passwd': [f'{name}:x:{number}:{number}:{name}:/dev/null:/sbin/nologin'
                   for name, number in APPLICATION_IDS.items()],
        'group': [f'{name}:x:{number}:' for name, number in APPLICATION_IDS.items()] +
                 [f'{CONFIG_GROUP}:x:{CONFIG_GID}:' + ','.join(APPLICATION_IDS)],
        'shadow': [f'{name}:!:0:0:99999:7:::' for name in APPLICATION_IDS],
    }


def add_application_accounts(target):
    databases = {}
    reserved_ids = {str(number) for number in (*APPLICATION_IDS.values(), CONFIG_GID)}
    lengths = {'passwd': 7, 'group': 4, 'shadow': 9}
    for database, additions in application_account_entries().items():
        path = target / 'etc' / database
        lines = path.read_text().splitlines()
        for line in lines:
            fields = line.split(':')
            if len(fields) != lengths[database]:
                raise ValueError('Invalid account database: /etc/' + database)
            if (fields[0] in APPLICATION_IDS or (database == 'group' and fields[0] == CONFIG_GROUP) or
                    (database in ('passwd', 'group') and fields[2] in reserved_ids)):
                raise ValueError('Packaged account conflicts with reserved application identity: ' + fields[0])
            if database == 'group' and set(fields[3].split(',')) & APPLICATION_IDS.keys():
                raise ValueError('Packaged group already grants access to an application account: ' + fields[0])
        databases[path] = lines + additions
    for path, lines in databases.items():
        path.write_text('\n'.join(lines) + '\n')


def configure(target, world=None):
    # Standard packaged OpenRC services own startup. Remote access is not enabled
    # until the distribution supplies validated persistent settings and host keys.
    (target / 'etc/inittab').write_text(
        '::sysinit:/sbin/openrc sysinit\n::sysinit:/sbin/openrc boot\n'
        '::wait:/sbin/openrc default\n::shutdown:/sbin/openrc shutdown\n')
    levels = {
        'sysinit': ('devfs', 'dmesg', 'mdev', 'hwdrivers'),
        'boot': ('modules', 'sysctl', 'hostname', 'loopback', 'bootmisc', 'syslog', 'klogd', 'k2-boot-splash'),
        'default': ('k2-storage', 'k2-startup-checker', 'networking', 'k2-ssh', 'chronyd', 'k2-boot-splash-finish'),
        'shutdown': ('killprocs', 'mount-ro'),
    }
    for source in sorted((ROOT / 'services/openrc').iterdir()):
        shutil.copyfile(source, target / 'etc/init.d' / source.name)
        (target / 'etc/init.d' / source.name).chmod(0o755)
    for level, services in levels.items():
        folder = target / 'etc/runlevels' / level
        folder.mkdir(parents=True, exist_ok=True)
        for service in services:
            if not (target / 'etc/init.d' / service).is_file():
                raise ValueError('Required packaged OpenRC service missing: ' + service)
            (folder / service).symlink_to('/etc/init.d/' + service)
    splash = target / 'usr/libexec/k2-unlocked/boot-splash'
    splash.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / 'services/platform/boot-splash', splash)
    splash.chmod(0o755)
    asset = target / 'usr/share/k2-unlocked/boot-splash.gif'
    asset.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / 'rootfs/profiles/system/assets/boot-splash.gif', asset)
    (target / 'etc/nginx/http.d/default.conf').unlink(missing_ok=True)
    (target / 'etc/hostname').write_text('k2-unlocked\n')
    title = (
        '██   ██ ██████          ██    ██ ███    ██ ██       ██████   ██████ ██   ██ ███████ ██████',
        '██  ██       ██         ██    ██ ████   ██ ██      ██    ██ ██      ██  ██  ██      ██   ██',
        '█████    █████          ██    ██ ██ ██  ██ ██      ██    ██ ██      █████   █████   ██   ██',
        '██  ██  ██              ██    ██ ██  ██ ██ ██      ██    ██ ██      ██  ██  ██      ██   ██',
        '██   ██ ███████          ██████  ██   ████ ███████  ██████   ██████ ██   ██ ███████ ██████',
    )
    width = max(map(len, title))
    slogan = 'Fully open • Tuned for Efficiency • Community driven'
    divider = ('─' * (width * 3 // 4)).center(width).rstrip()
    guides = 'Guides: [link coming soon]'
    (target / 'etc/motd').write_text(
        '\n\x1b[1;36m' + '\n'.join(title) + '\x1b[0m\n\n'
        + ' ' * ((width - len(slogan)) // 2) + '\x1b[1;97m' + slogan + '\x1b[0m\n'
        + divider + '\n\n',
        encoding='utf-8',
    )
    profile = target / 'etc/profile.d'
    profile.mkdir(exist_ok=True)
    (profile / '50-k2-login.sh').write_text(
        'case $- in\n'
        '    *i*)\n'
        "        PS1='\\u@\\h:\\w\\$ '\n"
        '        (\n'
        '        alpine="Based on Alpine Linux $(cat /etc/alpine-release)"\n'
        '        kernel="Linux kernel $(uname -r)"\n'
        f'        padding=$(({width} - ${{#alpine}} - ${{#kernel}} - 5))\n'
        '        [ "$padding" -gt 0 ] || padding=0\n'
        '        printf "%*s%s  •  %s\\n\\n" "$((padding / 2))" "" "$alpine" "$kernel"\n'
        f'        printf "%s\\n\\n" "{guides.center(width).rstrip()}"\n'
        '    ) ;;\n'
        'esac\n',
        encoding='utf-8',
    )
    (target / 'etc/fstab').write_text(
        '# Runtime RAM mounts only; distribution activation owns persistent storage.\n'
        'tmpfs /tmp tmpfs rw,nosuid,nodev,mode=1777,size=32m 0 0\n'
        'tmpfs /var/log tmpfs rw,nosuid,nodev,noexec,mode=0755,size=8m 0 0\n')
    (target / 'etc/network/interfaces').write_text('auto lo\niface lo inet loopback\n')
    home = target / 'root'
    home.mkdir(exist_ok=True)
    home.chmod(0o700)
    (home / '.profile').write_text('umask 077\n')
    (home / '.profile').chmod(0o644)
    (home / 'printer_data').symlink_to('/mnt/UDISK/.k2-unlocked/printer_data')
    for prefix, names in (
        (RUNTIME_PREFIX, ('klipper', 'moonraker', 'touchscreen', 'camera', 'creality-bridge')),
        ('var/www', ('fluidd', 'mainsail')),
    ):
        directory = target / prefix
        directory.mkdir(parents=True, exist_ok=True)
        directory.chmod(0o755)
        for name in names:
            application = directory / name
            application.mkdir()
            application.chmod(0o755)
            (home / name).symlink_to('/' + (Path(prefix) / name).as_posix())
    (target / 'mnt/UDISK').mkdir(mode=0o755, parents=True, exist_ok=True)
    (target / 'etc/k2-unlocked').mkdir(exist_ok=True)
    (target / 'etc/k2-unlocked/image-profile').write_text('system\n')
    (target / 'etc/k2-unlocked/defaults').mkdir(mode=0o755)
    password = target / 'etc/k2-unlocked/default-root.sha512'
    password.write_text('$6$K2DeveloperBase$Uu9Kqfu3Lg5gJO0PSBLelHQ3zPaq4yDPJ/QbBwHUY8I6Vpk/AZDt2rVqTuw6XwYnz/S90.SXqzsd2Wbh4Z24V1\n')
    password.chmod(0o600)
    (target / 'etc/modprobe.d').mkdir(exist_ok=True)
    (target / 'etc/modprobe.d/k2-radio.conf').write_text(
        '# Activate board firmware, calibration and identity before explicit module load.\n'
        'blacklist brcmfmac\n')
    (target / 'etc/k2-unlocked/no-authorized-keys').mkdir(mode=0o555)
    (target / 'etc/conf.d/networking').write_text(
        'rc_need="k2-storage"\ncfgfile="/run/k2-unlocked/interfaces"\n')
    (target / 'etc/conf.d/wpa_supplicant').write_text(
        'rc_need="k2-storage"\nwpa_supplicant_conf="/run/k2-unlocked/wpa_supplicant.conf"\n')
    (target / 'etc/conf.d/chronyd').write_text(
        'rc_need="k2-storage"\ncfgfile="/run/k2-unlocked/chrony.conf"\nFAST_STARTUP=yes\n')
    (target / 'etc/conf.d/syslog').write_text('SYSLOGD_OPTS="-t -s 128 -b 2"\n')
    shadow = target / 'etc/shadow'
    rows = []
    for line in shadow.read_text().splitlines():
        fields = line.split(':')
        if len(fields) != 9:
            raise ValueError('Invalid packaged shadow database')
        fields[1], fields[2] = '!', '0'
        rows.append(':'.join(fields))
    shadow.write_text('\n'.join(rows) + '\n')
    shadow.chmod(0o600)
    passwd = target / 'etc/passwd'
    rows = []
    for line in passwd.read_text().splitlines():
        fields = line.split(':')
        if len(fields) != 7 or (fields[2] == '0' and fields[0] != 'root'):
            raise ValueError('Unexpected packaged account')
        if fields[0] != 'root':
            fields[6] = '/sbin/nologin'
        rows.append(':'.join(fields))
    passwd.write_text('\n'.join(rows) + '\n')
    add_application_accounts(target)
    for name in ('passwd-', 'shadow-', 'group-', 'gshadow-'):
        (target / 'etc' / name).unlink(missing_ok=True)
    # apk's build-time transaction log contains wall-clock timestamps. Runtime
    # transactions will create their own log on the configured writable storage.
    (target / 'var/log/apk.log').unlink(missing_ok=True)
    if world is not None:
        # Installing explicit APK files creates checksum constraints for every
        # dependency. Keep a normal runtime world file while the build lock still
        # pins and checks the complete installed dependency closure.
        (target / 'etc/apk/world').write_text('\n'.join(sorted(world)) + '\n')


def install_helpers(target, compiler):
    executable = shutil.which(str(compiler))
    if executable is None:
        raise ValueError('Provide an ARM musl cross compiler with --cc')
    machine = subprocess.check_output([executable, '-dumpmachine'], text=True, timeout=10).strip()
    if not machine.startswith('arm') or '-linux-musl' not in machine:
        raise ValueError('The storage checker requires an ARM Linux musl toolchain')
    version = subprocess.check_output([executable, '--version'], text=True, timeout=10).splitlines()[0]
    if '/home/' in version or '/Users/' in version or str(ROOT) in version:
        raise ValueError('Compiler version contains a developer-PC path')
    destination = target / 'usr/libexec/k2-unlocked'
    destination.mkdir(parents=True, exist_ok=True)
    source = ROOT / 'rootfs/profiles/system/native/state-check.c'
    helper = destination / 'state-check'
    subprocess.run([executable, '-static', '-O2', '-std=c11', '-Wall', '-Wextra', '-Werror',
                    '-ffile-prefix-map=' + str(ROOT) + '=.', str(source), '-o', str(helper)],
                   check=True, timeout=120)
    data = helper.read_bytes()
    if len(data) < 52 or data[:6] != b'\x7fELF\x01\x01' or struct.unpack_from('<H', data, 18)[0] != 40:
        raise ValueError('Storage checker must be an ARM32 executable')
    for name in ('ssh-prepare', 'storage-prepare', 'provision-settings', 'boot-confirm', 'boot-selection',
                 'firmware-update'):
        shutil.copyfile(ROOT / 'services/platform' / name, destination / name)
        (destination / name).chmod(0o755)
    for name in ('trial_confirmation.py', 'moonraker_local.py'):
        shutil.copyfile(ROOT / 'services/platform' / name, destination / name)
        (destination / name).chmod(0o644)
    for source in UPDATE_BOOT_SOURCES:
        shutil.copyfile(source, destination / source.name)
        (destination / source.name).chmod(0o644)
    (target / 'etc/k2-unlocked/fw_env.config').write_text(
        '/dev/mmcblk0p2 0x0 0x20000\n/dev/mmcblk0p3 0x0 0x20000\n')
    return {'target': machine, 'version': version, 'driver_sha256': digest(Path(executable).resolve())}


def installed_packages(target):
    result = {}
    for entry in (target / 'lib/apk/db/installed').read_text().split('\n\n'):
        fields = dict(line.split(':', 1) for line in entry.splitlines() if ':' in line)
        if 'P' in fields:
            if fields['P'] in result:
                raise ValueError('Duplicate installed package')
            result[fields['P']] = fields['V']
    return result


def validate_target(target, expected):
    if installed_packages(target) != expected:
        raise ValueError('Installed package inventory differs from pinned inputs')
    required = ('sbin/apk', 'sbin/openrc', 'sbin/openrc-run', 'usr/sbin/dropbear', 'usr/bin/python3',
                'usr/bin/fw_printenv', 'usr/bin/fw_setenv',
                'usr/sbin/chronyd', 'sbin/ifup', 'sbin/wpa_supplicant',
                'sbin/modprobe', 'bin/findmnt', 'usr/bin/nano', 'usr/bin/curl', 'usr/bin/zip',
                'usr/bin/unzip', 'usr/bin/less', 'usr/bin/wget', 'usr/sbin/nginx',
                'usr/bin/ffmpeg', 'usr/sbin/iwgetid', 'usr/bin/taskset', 'usr/bin/openssl',
                'etc/ssl/certs/ca-certificates.crt')
    for name in required:
        path = target / name
        if not (path.is_file() or path.is_symlink()):
            raise ValueError('Required packaged runtime file missing: ' + name)
    if os.path.lexists(target / 'etc/nginx/http.d/default.conf'):
        raise ValueError('Packaged nginx default server is present')
    if any(os.path.lexists(level / 'nginx') for level in (target / 'etc/runlevels').iterdir()):
        raise ValueError('Generic system has an enabled web server')
    if (target / 'usr/libexec/k2-unlocked/storage-activate').exists():
        raise ValueError('Distribution storage activation is not a generic platform input')
    forbidden = ('k2-minimal', 'k2-diagnostic', 'k2-slotlog', 'kernel-test')
    for path in target.rglob('*'):
        name = path.name
        relative = path.relative_to(target).as_posix()
        if (name.startswith(forbidden) or name in ('authorized_keys', 'ssh_password_hash',
                'root-password.sha512') or relative == 'etc/wpa_supplicant/wpa_supplicant.conf' or
                (name.startswith('dropbear_') and name.endswith('_host_key'))):
            raise ValueError('Private provisioning or diagnostic payload in generic system')
    rows = [line.split(':') for line in (target / 'etc/shadow').read_text().splitlines()]
    if any(len(row) != 9 or row[1] != '!' for row in rows):
        raise ValueError('Generic system contains an unlocked account')
    users = [line.split(':') for line in (target / 'etc/passwd').read_text().splitlines()]
    if (any(len(user) != 7 for user in users) or
            [user[0] for user in users if user[2] == '0'] != ['root'] or
            any(user[0] != 'root' and user[6] != '/sbin/nologin' for user in users)):
        raise ValueError('Only root may have an interactive account')
    if not any(user[0] == 'klogd' and user[2] != '0' and user[6] == '/sbin/nologin' for user in users):
        raise ValueError('Packaged kernel logger lacks its non-login service account')
    for database, expected_entries in application_account_entries().items():
        lines = (target / 'etc' / database).read_text().splitlines()
        installed = [line for line in lines if line.partition(':')[0] in (APPLICATION_IDS.keys() | {CONFIG_GROUP})]
        if sorted(installed) != sorted(expected_entries):
            raise ValueError('Application service account contract differs in /etc/' + database)



def package_ownership(target):
    """Recover target IDs from apk's database; PRoot does not persist chown."""
    owners = {}
    for record in (target / 'lib/apk/db/installed').read_text().split('\n\n'):
        folder = filename = None
        for line in record.splitlines():
            if line.startswith('F:'):
                folder, filename = line[2:], None
            elif line.startswith('R:'):
                if folder is None:
                    raise ValueError('Package file lacks a directory')
                filename = folder + '/' + line[2:]
            elif line.startswith(('M:', 'a:')):
                name = folder if line[0] == 'M' else filename
                fields = line[2:].split(':')
                if (not name or name.startswith('/') or
                        any(part in ('', '.', '..') for part in name.split('/')) or
                        len(fields) != 3 or not all(re.fullmatch('[0-9]+', value) for value in fields[:2])):
                    raise ValueError('Invalid packaged ownership record')
                owner = tuple(map(int, fields[:2]))
                if name in owners and owners[name] != owner:
                    raise ValueError('Conflicting packaged ownership')
                owners[name] = owner
    return owners


def development_headers(target):
    paths = (target / 'usr/include', target / 'usr/lib')
    return sorted(path.relative_to(target).as_posix() for directory in paths
                  for path in directory.rglob('*')
                  if path.is_file() and path.suffix in {'.h', '.hpp', '.pxd'})


def venv_build_files(target):
    prefix = target / RUNTIME_PREFIX / 'venvs'
    suffixes = {'.a', '.asm', '.c', '.cpp', '.obj', '.pyc'}
    return sorted(path.relative_to(target).as_posix() for path in prefix.rglob('*')
                  if path.is_file() and (path.suffix in suffixes or path.name == 'cffi-gen-src'))


def export_tar(target, destination, omit=()):
    # Preserve packaged target IDs, never the build host's ownership. PRoot's
    # fake-root view cannot be used to stat target IDs from the host filesystem.
    owners = package_ownership(target)
    omitted = set(omit)

    def normalized(info):
        if info.name in omitted:
            return None
        info.uid, info.gid = owners.get(info.name, (0, 0))
        if info.name == RUNTIME_PREFIX or info.name.startswith(RUNTIME_PREFIX + '/'):
            if info.isdir():
                info.mode = 0o755
            elif info.isfile() or info.islnk():
                info.mode = 0o755 if info.mode & 0o111 else 0o644
        info.uname = info.gname = ''
        info.mtime = 0
        info.pax_headers = {}
        return info
    with tarfile.open(destination, 'w', format=tarfile.PAX_FORMAT) as archive:
        for path in sorted(target.rglob('*')):
            archive.add(path, arcname=path.relative_to(target).as_posix(),
                        recursive=False, filter=normalized)


def build(args):
    record = None
    mode = getattr(args, 'build_mode', None)
    if mode:
        import build_identity
        record = build_identity.identity(ROOT, mode)
    inputs = source_inputs()
    if record:
        for path in (ROOT / 'VERSION', Path(__file__).with_name('build_identity.py')):
            inputs[path.relative_to(ROOT).as_posix()] = digest(path)
    lock = read_lock(args.lock)
    output = args.output.resolve()
    if output.exists():
        raise ValueError('Use a new output directory; builds never merge target trees')
    cache = args.cache.resolve()
    cache.mkdir(parents=True, exist_ok=True)
    base = cached(lock['base'], cache, args.fetch)
    packages = [cached(item, cache, args.fetch) for item in lock['packages']]
    proot, qemu = args.proot.resolve(), args.qemu.resolve()
    if not proot.is_file() or not qemu.is_file():
        raise ValueError('Provide host PRoot and qemu-arm executables')
    target = output / 'target'
    target.mkdir(parents=True)
    extract_base(base, target)
    expected_packages = installed_packages(target)
    base_world = set((target / 'etc/apk/world').read_text().splitlines())
    expected_packages.update({item['name']: item['version'] for item in lock['packages']})
    env = dict(os.environ, PROOT_NO_SECCOMP='1', LC_ALL='C', TZ='UTC', SOURCE_DATE_EPOCH='0',
               OPENBLAS_NUM_THREADS='1')
    # Use only locked local package files; package signatures are verified against
    # the keys in the checksum-verified official minirootfs. Run actual ARM package
    # scripts/triggers so accounts, links and certificates match installed packages.
    command = guest_command(proot, qemu, target, cache, [
        '/sbin/apk', '--no-network', '--no-cache', '--repositories-file', '/dev/null',
        # The staging filesystem may be RAM-backed. Its installed state is
        # exported below, so it does not rely on apk's reboot-time cache.
        'add', '--force-non-repository', *('/packages/' + path.name for path in packages)])
    subprocess.run(command, env=env, check=True, timeout=600)
    finish_base_bootstrap(proot, qemu, target, cache, packages, env)
    configure(target, base_world | set(lock['requested']))
    compiler = install_helpers(target, args.cc)
    validate_target(target, expected_packages)
    runtime = json.loads(subprocess.check_output(
        guest_command(proot, qemu, target, cache, ['/usr/bin/python3', '-B', '-c', PYTHON_PROBE]),
        env=env, text=True, timeout=60))
    check_python_runtime(runtime, lock)
    runtime_dependencies = None
    if args.wheelhouse is not None:
        import runtime_python

        def runtime_command(staging, argv):
            return guest_command(proot, qemu, target, cache, argv,
                                 extra_binds=((staging, '/python-install'),))

        runtime_dependencies = runtime_python.install(
            PYTHON_LOCK, args.wheelhouse.resolve(), output / 'python-install',
            runtime_command, env, digest)
    subprocess.run(guest_command(proot, qemu, target, cache, ['/usr/sbin/nginx', '-v']),
                   env=env, check=True, timeout=30)
    subprocess.run(guest_command(proot, qemu, target, cache, [
        '/bin/sh', '-ec', 'test -x /usr/bin/taskset; exec /usr/bin/taskset --version']),
        env=env, check=True, timeout=30)
    ffmpeg = ['/usr/bin/ffmpeg', '-hide_banner']
    decoders = subprocess.check_output(guest_command(proot, qemu, target, cache, [*ffmpeg, '-decoders']),
                                       env=env, text=True, timeout=60)
    if not re.search(r'^\s*V\S*\s+h264\s', decoders, re.MULTILINE):
        raise ValueError('FFmpeg lacks the camera snapshot H.264 decoder')
    jpeg = subprocess.check_output(guest_command(proot, qemu, target, cache, [
        *ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=s=16x16',
        '-frames:v', '1', '-threads', '1', '-c:v', 'mjpeg', '-f', 'image2pipe', '-']),
        env=env, timeout=60)
    if not (jpeg.startswith(b'\xff\xd8') and jpeg.endswith(b'\xff\xd9')):
        raise ValueError('FFmpeg did not produce a JPEG snapshot')
    if record:
        if build_identity.identity(ROOT, mode) != record:
            raise ValueError('Platform build identity changed during assembly')
        release = target / 'usr/lib/os-release'
        with release.open('a', encoding='utf-8') as stream:
            stream.write(f'K2_PLATFORM_VERSION="{record["platform_version"]}"\n')
            stream.write(f'BUILD_ID="{record["source_revision"]}"\n')
        (target / 'etc/k2-unlocked/build.json').write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')
    if source_inputs() != {name: value for name, value in inputs.items()
                           if name not in ('VERSION', 'scripts/build/build_identity.py')}:
        raise ValueError('Platform sources changed during the build')
    artifacts = output / 'artifacts'
    artifacts.mkdir()
    archive = artifacts / 'rootfs.tar'
    # Preserve headers in the build tree for the disposable wheel builder only.
    removed_headers = development_headers(target)
    removed_build_files = venv_build_files(target)
    export_tar(target, archive, omit=removed_headers + removed_build_files)
    manifest = dict(schema=1, profile='k2-base-system', build_profile='system',
                    distribution='alpine', distribution_version=lock['version'], arch=lock['arch'],
                    package_lock_sha256=digest(args.lock), installable=False, hardware_qualified=False,
                    inputs=inputs,
                    compiler=compiler,
                    python=runtime, component_python=runtime_dependencies,
                    removed_development_headers=removed_headers,
                    removed_venv_build_files=removed_build_files,
                    packages=expected_packages,
                    contains_credentials=False, contains_printer_identity=False,
                    artifacts={'rootfs.tar': {'sha256': digest(archive), 'bytes': archive.stat().st_size}},
                    scope='Base userspace; persistent activation, kernel pairing and boot qualification are separate.')
    manifest.update(record or {})
    (artifacts / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    print('Assembled locked Alpine ARMv7 base userspace; no printer accessed.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-mode', choices=('candidate', 'release'),
                        help='Use the tracked Platform VERSION for image metadata')
    parser.add_argument('--lock', type=Path, default=LOCK)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--proot', type=Path, required=True)
    parser.add_argument('--qemu', type=Path, required=True)
    parser.add_argument('--cc', default='arm-linux-musleabihf-gcc', help='ARM musl cross compiler for the storage checker')
    parser.add_argument('--wheelhouse', type=Path,
                        help='Install component dependency environments from a local ARM wheelhouse')
    parser.add_argument('--fetch', action='store_true', help='Download missing checksum-pinned inputs')
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, tarfile.TarError) as error:
        parser.exit(1, 'Alpine build failed: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
