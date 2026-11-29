"""Policy for an external, read-only K2 Plus rootfs. No printer I/O."""
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
MODULES = {'cfg80211.ko', 'brcmutil.ko', 'brcmfmac.ko',
           'brcmfmac-wcc.ko', 'brcmfmac-cyw.ko', 'brcmfmac-bca.ko'}


def configuration(base):
    fragment = (ROOT / 'kernel/configs/minimal_linux.fragment').read_text()
    keys = set(re.findall(r'^(?:# )?(CONFIG_\w+)(?:=| is not set)', fragment, re.M))
    lines = [line for line in base.splitlines()
             if not any(line.startswith(key + '=') or line == '# ' + key + ' is not set' for key in keys)]
    return '\n'.join(lines) + '\n' + fragment


def check_config(text, diagnostic):
    settings = dict(re.findall(r'^CONFIG_(\w+)=(.*)$', text, re.M))
    forbidden = set(diagnostic.FORBIDDEN) - {'MODULES'}
    forbidden |= {'MODULE_UNLOAD', 'K2_PERIPHERAL_DIAGNOSTICS', 'K2_STOCK_WATCHDOG_WAIT', 'PWM', 'K2_PWM',
                  'GPIO_CDEV', 'GPIO_SYSFS', 'SPI_SPIDEV', 'BLK_DEV_INITRD'}
    if any(settings.get(name) in ('y', 'm') for name in forbidden):
        raise ValueError('Minimal Linux enabled a forbidden hardware interface')
    required = set(diagnostic.REQUIRED) - {'CFG80211', 'BRCMFMAC', 'INITRAMFS_COMPRESSION_NONE', 'BLK_DEV_INITRD'}
    required |= {'MODULES', 'K2_MINIMAL_LINUX', 'K2_MINIMAL_ROOT_GUARD', 'K2_WATCHDOG_FIRST', 'SQUASHFS',
                 'SQUASHFS_ZLIB', 'UNIX98_PTYS', 'DEVTMPFS', 'DEVTMPFS_MOUNT',
                 'CFG80211_REQUIRE_SIGNED_REGDB', 'CFG80211_USE_KERNEL_REGDB_KEYS', 'CRYPTO_SHA256'}
    if any(settings.get(name) != 'y' for name in required):
        raise ValueError('Minimal Linux lacks a required filesystem, driver or policy setting')
    if {name for name, value in settings.items() if value == 'm'} != {'CFG80211', 'BRCMFMAC', 'BRCMUTIL'}:
        raise ValueError('Only the three expected wireless modules are permitted')
    if settings.get('INITRAMFS_SOURCE', '""') != '""' or settings.get('EXTRA_FIRMWARE', '""') != '""':
        raise ValueError('Minimal Linux requires an external root and no embedded firmware')
    if settings.get('LOCALVERSION') != '"-k2-unlocked-minimal"':
        raise ValueError('Minimal Linux kernel release must identify its profile')
    cmdline = settings.get('CMDLINE', '').strip('"').split()
    required_args = {'init=/usr/sbin/k2-minimal-init', 'rootwait', 'ro', 'panic=0', 'clk_ignore_unused',
                     'pd_ignore_unused', 'regulator_ignore_unused'}
    if (not required_args <= set(cmdline) or any(x == 'rw' or x.startswith(('root=', 'rdinit=')) for x in cmdline) or
            [x for x in cmdline if x.startswith('init=')] != ['init=/usr/sbin/k2-minimal-init']):
        raise ValueError('Minimal Linux requires a runtime-selected read-only root')


def package_modules(obj, artifacts):
    paths = sorted(obj.rglob('*.ko'))
    if {p.name for p in paths} != MODULES or len(paths) != len(MODULES):
        raise ValueError('Unexpected module inventory')
    release = (obj / 'include/config/kernel.release').read_text().strip()
    if not re.fullmatch(r'6\.18\.37(?:[-+][A-Za-z0-9._+-]+)?', release):
        raise ValueError('Invalid module release directory')
    if not shutil.which('depmod'):
        raise ValueError('Module packaging requires the host kmod depmod tool')
    with tempfile.TemporaryDirectory(prefix='k2-modules-', dir=artifacts) as directory:
        root = Path(directory)
        destination = root / 'lib/modules' / release
        for path in paths:
            target = destination / 'kernel' / path.relative_to(obj)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        for name in ('modules.builtin', 'modules.builtin.modinfo'):
            shutil.copyfile(obj / name, destination / name)
        order = (obj / 'modules.order').read_text().splitlines()
        (destination / 'modules.order').write_text(''.join('kernel/' + line + '\n' for line in order))
        subprocess.run(['depmod', '-b', str(root), '-a', release], check=True)
        with tarfile.open(artifacts / 'modules.tar', 'w', format=tarfile.USTAR_FORMAT) as archive:
            for path in sorted(root.rglob('*')):
                if not path.is_file():
                    continue
                info = archive.gettarinfo(str(path), path.relative_to(root).as_posix())
                info.uid = info.gid = info.mtime = 0
                info.uname = info.gname = ''
                info.mode = 0o644
                with path.open('rb') as stream:
                    archive.addfile(info, stream)
