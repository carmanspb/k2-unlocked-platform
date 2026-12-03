# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Policy for an external, read-only K2 Plus rootfs. No printer I/O."""
from pathlib import Path
import importlib.util
import re

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('kernel_modules', ROOT / 'kernel/build/kernel-modules.py')
module_packager = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module_packager)
MODULES = module_packager.WIRELESS_MODULES
spec = importlib.util.spec_from_file_location('paired_image_policy', ROOT / 'shared/pair_image.py')
pair_image = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pair_image)


def manifest_kernel_release(manifest):
    release = manifest.get('module_release', pair_image.LEGACY_KERNEL_RELEASE)
    if not pair_image.valid_kernel_release(release):
        raise ValueError('Unknown minimal kernel release')
    return release
PERIPHERAL_REQUIRED = {'DRM', 'DRM_SUN4I', 'DRM_SUN8I_MIXER', 'DRM_PANEL', 'K2_PANEL',
                       'DRM_FBDEV_EMULATION', 'DRM_CLIENT_DEFAULT_FBDEV', 'FB',
                       'INPUT_EVDEV', 'MEDIA_SUPPORT', 'VIDEO_DEV', 'USB_VIDEO_CLASS'}
PERIPHERAL_FORBIDDEN = {'DRM_SUN4I_HDMI', 'DRM_SUN4I_BACKEND', 'DRM_SUN6I_DSI', 'DRM_SUN8I_DW_HDMI',
                        'DRM_SIMPLEDRM', 'FB_SIMPLE', 'MEDIA_SUBDRV_AUTOSELECT', 'MEDIA_PLATFORM_SUPPORT',
                        'MEDIA_TEST_SUPPORT', 'VIDEO_CAMERA_SENSOR', 'VIDEO_CAMERA_LENS',
                        'VIDEO_V4L2_SUBDEV_API', 'USB_VIDEO_CLASS_INPUT_EVDEV', 'INPUT_UINPUT'}


def peripheral_enabled(text):
    return 'CONFIG_K2_PERIPHERAL_DIAGNOSTICS=y' in text.splitlines()


def configuration(base):
    fragment = (ROOT / 'kernel/configs/minimal_linux.fragment').read_text()
    keys = set(re.findall(r'^(?:# )?(CONFIG_\w+)(?:=| is not set)', fragment, re.M))
    lines = [line for line in base.splitlines()
             if not any(line.startswith(key + '=') or line == '# ' + key + ' is not set' for key in keys)]
    return '\n'.join(lines) + '\n' + fragment


def check_config(text, diagnostic, localversion='-k2-unlocked-minimal'):
    settings = dict(re.findall(r'^CONFIG_(\w+)=(.*)$', text, re.M))
    if settings.get('WATCHDOG_OPEN_TIMEOUT') != '0':
        raise ValueError('Minimal boot watchdog handling must not expire before userspace opens it')
    forbidden = set(diagnostic.FORBIDDEN) - {'MODULES'}
    forbidden |= {'MODULE_UNLOAD', 'K2_PERIPHERAL_DIAGNOSTICS', 'K2_STOCK_WATCHDOG_WAIT', 'PWM', 'K2_PWM',
                  'GPIO_CDEV', 'GPIO_SYSFS', 'SPI_SPIDEV', 'BLK_DEV_INITRD', 'USB_ACM', 'USB_SERIAL'}
    if peripheral_enabled(text):
        forbidden -= {'K2_PERIPHERAL_DIAGNOSTICS', 'K2_PANEL', 'DRM', 'MEDIA_SUPPORT', 'INPUT_EVDEV'}
        forbidden |= PERIPHERAL_FORBIDDEN
        if any(settings.get(name) != 'y' for name in PERIPHERAL_REQUIRED):
            raise ValueError('Minimal peripheral batch requires the complete guarded display/input/UVC set')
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
    if settings.get('LOCALVERSION') != f'"{localversion}"':
        raise ValueError('Minimal Linux kernel release must identify its profile')
    cmdline = settings.get('CMDLINE', '').strip('"').split()
    required_args = {'init=/usr/sbin/k2-minimal-init', 'rootwait', 'ro', 'panic=0', 'clk_ignore_unused',
                     'pd_ignore_unused', 'regulator_ignore_unused'}
    if (not required_args <= set(cmdline) or any(x == 'rw' or x.startswith(('root=', 'rdinit=')) for x in cmdline) or
            [x for x in cmdline if x.startswith('init=')] != ['init=/usr/sbin/k2-minimal-init']):
        raise ValueError('Minimal Linux requires a runtime-selected read-only root')


def package_modules(obj, artifacts):
    module_packager.package_modules(obj, artifacts, expected_names=MODULES)
