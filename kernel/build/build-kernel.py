#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Build an experimental, explicitly selected K2 kernel from a pinned archive."""
import argparse
from collections import namedtuple
import hashlib
import importlib.util
import json
import os
import re
import runpy
from pathlib import Path
import shutil
import subprocess
import tarfile
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'shared'))
from build_cache import cached

VERSION = '6.18.66'
ARCHIVE_SHA256 = 'ec20b4abccab56c0656ae93aa869d650b3436edb6a88cf557b66fb44911811a9'
# Installation and trial eligibility stay narrower than the ARM test targets.
MODELS = ('k2-plus', 'k2-pro')
DEVICE_TREES = (*MODELS, 'k2')
MARKER = '.k2-kernel-build'


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def source_marker():
    # Applying today's patches cannot remove patches left in an extracted workspace.
    support = ROOT / 'kernel/build/apply-kernel-support.py'
    patches = sorted((ROOT / 'kernel/patches' / VERSION).glob('*.patch'))
    digest = hashlib.sha256()
    for path in (support, *patches):
        digest.update(path.name.encode() + b'\0' + bytes.fromhex(sha256(path)))
    return f'{ARCHIVE_SHA256}\n{digest.hexdigest()}\n'


def prepare(archive, output, reuse):
    if sha256(archive) != ARCHIVE_SHA256:
        raise ValueError('Linux source archive checksum mismatch')
    marker = source_marker()
    if output.exists() and any(output.iterdir()):
        if not reuse or not (output / MARKER).is_file() or (output / MARKER).read_text() != marker:
            raise ValueError('Use a fresh output directory; --reuse requires a matching source and patch set')
        return output / f'linux-{VERSION}'
    output.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, 'r:xz') as source:
        source.extractall(output, filter='data')
    (output / MARKER).write_text(marker)
    return output / f'linux-{VERSION}'


def recreate_shared_artifacts(release):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]*', release):
        raise ValueError('Invalid shared kernel artifact directory name')
    parent = ROOT / 'kernel/artifacts'
    target = parent / release
    if parent.is_symlink() or target.is_symlink():
        raise ValueError('Refusing a symlink in the shared kernel artifact path')
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    return target


def protect_private_initramfs(output, data):
    # The NUL-terminated newc filename is absent from ordinary diagnostic init.
    private = b'wireless.expected-mac\0' in data
    if private:
        os.umask(0o077)
        output.chmod(0o700)
    return private


KernelProfile = namedtuple('KernelProfile', 'shared profile minimal maintenance developer_slot peripheral '
                           'stock_wait model_restart watchdog_first pwm_controller')
BuildIdentity = namedtuple('BuildIdentity', 'standard_version expected_release record mode localversion')


def select_profile(args):
    if args.model not in MODELS:
        raise ValueError('Select k2-plus or k2-pro; base K2 is available through --shared only')
    shared = getattr(args, 'shared', False)
    if args.jobs < 1:
        raise ValueError('Jobs must be positive')
    profile = getattr(args, 'profile', 'standard')
    minimal = profile == 'minimal-ssh'
    maintenance = getattr(args, 'maintenance_initramfs', None)
    if maintenance and (profile != 'standard' or args.model != 'k2-plus'
                        or getattr(args, 'initramfs', None)):
        raise ValueError('Maintenance initramfs requires the Plus standard kernel')
    developer_slot = getattr(args, 'developer_slot', None) or ('B' if getattr(args, 'developer_slot_b', False) else None)
    if developer_slot and (args.model != 'k2-plus' or profile != 'standard' or getattr(args, 'initramfs', None) or maintenance):
        raise ValueError('A developer kernel requires a Plus standard kernel without initramfs')
    if minimal and (args.model != 'k2-plus' or getattr(args, 'initramfs', None) is not None):
        raise ValueError('Minimal Linux requires K2 Plus and an external rootfs, without --initramfs')
    peripheral = getattr(args, 'peripheral_drivers', False)
    stock_wait = getattr(args, 'stock_watchdog_wait_probe', False)
    watchdog_probe = getattr(args, 'watchdog_first_restart_probe', False)
    watchdog_diagnostic = profile == 'diagnostic' and args.model == 'k2-plus' and peripheral
    if watchdog_probe and not (minimal or developer_slot or watchdog_diagnostic):
        raise ValueError('Watchdog-first probe requires a K2 Plus developer or peripheral diagnostic kernel')
    model_restart = profile == 'standard' and not developer_slot
    watchdog_first = minimal or watchdog_probe or bool(developer_slot)
    if watchdog_first and stock_wait:
        raise ValueError('Watchdog-first and stock watchdog wait are separate reset experiments')
    if stock_wait and (profile != 'diagnostic' or args.model != 'k2-plus' or not peripheral):
        raise ValueError('Stock watchdog wait probe requires the Plus peripheral diagnostic profile')
    pwm_controller = getattr(args, 'backlight_pwm_controller', False) or (peripheral and not minimal)
    if peripheral and (profile not in ('diagnostic', 'minimal-ssh') or args.model != 'k2-plus'):
        raise ValueError('Peripheral diagnostics require a K2 Plus diagnostic or minimal profile')
    if pwm_controller and (profile != 'diagnostic' or args.model != 'k2-plus'):
        raise ValueError('Backlight PWM controller diagnostics require the K2 Plus diagnostic profile')
    if shared and (not model_restart or args.model != 'k2-plus' or
                   getattr(args, 'initramfs', None)):
        raise ValueError('--shared requires the standard kernel')
    return KernelProfile(shared, profile, minimal, maintenance, developer_slot, peripheral,
                         stock_wait, model_restart, watchdog_first, pwm_controller)


def kernel_version():
    from build_identity import component_version
    return component_version(ROOT, 'kernel')


def select_identity(args, options):
    shared, profile, minimal = options.shared, options.profile, options.minimal
    maintenance, developer_slot = options.maintenance, options.developer_slot
    peripheral, model_restart = options.peripheral, options.model_restart
    localversion = None
    standard_version = None
    if model_restart and (shared or not maintenance):
        standard_version = kernel_version()
    expected_release = None
    record = None
    mode = getattr(args, 'build_mode', None)
    if mode:
        import build_identity
        if developer_slot or not (profile == 'standard' or
                                  (minimal and args.model == 'k2-plus' and peripheral)):
            raise ValueError('Versioned builds cover standard and K2 Plus minimal peripheral profiles')
        record = build_identity.identity(ROOT, mode)
        expected_release = build_identity.kernel_release(VERSION, standard_version or kernel_version(), profile)
    if standard_version:
        expected_release = f'{VERSION}-k2unlocked-{standard_version}'
        if len(expected_release) > 64:
            raise ValueError('Kernel release exceeds Linux’s 64-byte limit')
    if expected_release:
        localversion = expected_release[len(VERSION):]
    return BuildIdentity(standard_version, expected_release, record, mode, localversion)


def prepare_sources(args, shared):
    archive, output = args.source_archive.resolve(), args.output.resolve()
    if shared and any(path.is_relative_to((ROOT / 'kernel/artifacts').resolve()) for path in (archive, output)):
        raise ValueError('Keep source archives and build workspaces outside kernel/artifacts')
    source = prepare(archive, output, args.reuse)
    spec = importlib.util.spec_from_file_location('support', ROOT / 'kernel/build/apply-kernel-support.py')
    support = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(support)
    support.apply(source)
    obj = output / 'build'
    obj.mkdir(exist_ok=True)
    return output, source, support, obj


def configure_base(obj, options):
    profile, minimal, developer_slot = options.profile, options.minimal, options.developer_slot
    stock_wait, model_restart = options.stock_wait, options.model_restart
    watchdog_first = options.watchdog_first
    minimal_profile = command_line = None
    boot_spec = ROOT / 'platform/diagnostics/boot_spec.py'
    config_name = 'diagnostic_defconfig' if profile in ('diagnostic', 'minimal-ssh') else 'k2_defconfig'
    shutil.copyfile(ROOT / 'kernel/configs' / config_name, obj / '.config')
    if minimal:
        spec = importlib.util.spec_from_file_location('minimal_profile', ROOT / 'kernel/validate/minimal-kernel-profile.py')
        minimal_profile = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(minimal_profile)
        (obj / '.config').write_text(minimal_profile.configuration((obj / '.config').read_text()))
    if developer_slot:
        command_line = runpy.run_path(str(boot_spec))['command_line'](developer_slot)
        with (obj / '.config').open('a') as config:
            config.write(f'CONFIG_CMDLINE="{command_line}"\nCONFIG_CMDLINE_FORCE=y\n')
    if stock_wait:
        with (obj / '.config').open('a') as config:
            config.write('CONFIG_K2_STOCK_WATCHDOG_WAIT=y\n')
    if watchdog_first:
        with (obj / '.config').open('a') as config:
            config.write('CONFIG_K2_WATCHDOG_FIRST=y\n')
    if model_restart:
        with (obj / '.config').open('a') as config:
            config.write('CONFIG_K2_MODEL_RESTART=y\n')
    return minimal_profile, command_line


def configure_pwm(obj):
    text = (obj / '.config').read_text()
    symbols = ('PWM', 'K2_PWM', 'K2_PWM_BACKLIGHT_ONLY', 'PWM_SYSFS')
    text = '\n'.join(line for line in text.splitlines()
                     if not any(line.startswith('CONFIG_' + name + '=') or
                                line == '# CONFIG_' + name + ' is not set'
                                for name in symbols))
    text += '\nCONFIG_PWM=y\nCONFIG_K2_PWM=y\nCONFIG_K2_PWM_BACKLIGHT_ONLY=y\n'
    text += '# CONFIG_PWM_SYSFS is not set\n'
    (obj / '.config').write_text(text)


def configure_peripherals(obj, minimal):
    enabled = ('K2_PERIPHERAL_DIAGNOSTICS', 'DRM', 'DRM_SUN4I', 'DRM_SUN8I_MIXER',
               'DRM_FBDEV_EMULATION', 'DRM_CLIENT_DEFAULT_FBDEV', 'FB', 'K2_PANEL',
               'INPUT_EVDEV', 'INPUT_MISC', 'INPUT_UINPUT', 'MEDIA_SUPPORT', 'MEDIA_SUPPORT_FILTER',
               'MEDIA_CAMERA_SUPPORT', 'MEDIA_USB_SUPPORT', 'VIDEO_DEV', 'USB_VIDEO_CLASS')
    disabled = ('DRM_SUN4I_HDMI', 'DRM_SUN4I_BACKEND', 'DRM_SUN6I_DSI', 'DRM_SUN8I_DW_HDMI',
                'USB_VIDEO_CLASS_INPUT_EVDEV', 'MEDIA_SUBDRV_AUTOSELECT', 'MEDIA_PLATFORM_SUPPORT', 'MEDIA_TEST_SUPPORT',
                'MEDIA_ANALOG_TV_SUPPORT', 'MEDIA_DIGITAL_TV_SUPPORT', 'MEDIA_RADIO_SUPPORT',
                'MEDIA_SDR_SUPPORT', 'VIDEO_CAMERA_SENSOR', 'VIDEO_CAMERA_LENS', 'VIDEO_V4L2_SUBDEV_API', 'FB_SIMPLE', 'DRM_SIMPLEDRM')
    if minimal:
        enabled = tuple(name for name in enabled if name != 'INPUT_UINPUT')
        disabled += ('INPUT_UINPUT', 'USB_ACM', 'USB_SERIAL')
    names = set(enabled + disabled)
    text = '\n'.join(line for line in (obj / '.config').read_text().splitlines()
                     if not any(line.startswith('CONFIG_' + name + '=') or
                                line == '# CONFIG_' + name + ' is not set' for name in names))
    text += '\n' + ''.join('CONFIG_' + name + '=y\n' for name in enabled)
    text += ''.join('# CONFIG_' + name + ' is not set\n' for name in disabled)
    (obj / '.config').write_text(text)


def configure_initramfs(args, options, identity, source, obj, output):
    profile, maintenance = options.profile, options.maintenance
    expected_release, localversion = identity.expected_release, identity.localversion
    if expected_release:
        config_path = obj / '.config'
        text = re.sub(r'^CONFIG_LOCALVERSION=.*$', f'CONFIG_LOCALVERSION="{localversion}"',
                      config_path.read_text(), flags=re.M)
        config_path.write_text(text)
    initramfs_hash = None
    private_identity = False
    if profile == 'diagnostic' or maintenance:
        initramfs = maintenance or getattr(args, 'initramfs', None)
        if initramfs is None:
            raise ValueError('Diagnostic builds require --initramfs from the userspace build')
        data = initramfs.read_bytes()
        if not data.startswith(b'070701'):
            raise ValueError('Expected an uncompressed newc initramfs')
        private_identity = protect_private_initramfs(output, data)
        if maintenance and private_identity:
            raise ValueError('Maintenance initramfs must not contain per-printer inputs')
        target = source / 'k2-diagnostic'
        target.mkdir(exist_ok=True)
        (target / 'initramfs.cpio').write_bytes(data)
        initramfs_hash = sha256(target / 'initramfs.cpio')
        with (obj / '.config').open('a') as config:
            config.write('CONFIG_INITRAMFS_SOURCE="k2-diagnostic/initramfs.cpio"\n')
            if maintenance:
                config.write('CONFIG_BLK_DEV_INITRD=y\n'
                             'CONFIG_KERNEL_GZIP=n\nCONFIG_KERNEL_XZ=y\n'
                             'CONFIG_INITRAMFS_COMPRESSION_GZIP=n\nCONFIG_INITRAMFS_COMPRESSION_XZ=y\n')
    return initramfs_hash, private_identity


def validate_c_toolchain(config):
    lines = set(config.splitlines())
    if {'CONFIG_RUST=y', 'CONFIG_RUST=m'} & lines:
        raise ValueError('Rust is not supported by the C-only kernel build')
    if not {'CONFIG_RUSTC_VERSION=0', 'CONFIG_RUSTC_LLVM_VERSION=0'} <= lines:
        raise ValueError('Unexpected ambient Rust toolchain detection')
    if any(line.startswith('CONFIG_RUSTC_HAS_') and line.endswith('=y') for line in lines):
        raise ValueError('Unexpected ambient Rust toolchain capabilities')
    if 'CONFIG_CC_CAN_LINK=y' not in lines:
        raise ValueError('ARM userspace link test failed; install the target C library development headers')


def kernel_make(args, source, obj):
    if re.search(r'^CONFIG_RUST=[ym]$', (obj / '.config').read_text(), re.M):
        raise ValueError('Rust is not supported by the C-only kernel build')
    env = os.environ.copy()
    env.update(KBUILD_BUILD_USER='builder', KBUILD_BUILD_HOST='k2-unlocked',
               KBUILD_BUILD_TIMESTAMP='Thu Jan 1 00:00:00 UTC 1970',
               KBUILD_BUILD_VERSION='1', SOURCE_DATE_EPOCH='0', LC_ALL='C')
    make = ['make', '-C', str(source), f'O={obj}', 'ARCH=arm',
            f'CROSS_COMPILE={args.cross_compile}', 'RUSTC=/bin/false']
    # The C-only kernel must not embed capability probes for an unrelated host
    # Rust installation. Kbuild still resolves its real compiler/linker probes.
    subprocess.run(make + ['olddefconfig'], env=env, check=True)
    validate_c_toolchain((obj / '.config').read_text())
    return make, env


def validate_configuration(config, options, identity, minimal_profile, command_line):
    profile, minimal, developer_slot = options.profile, options.minimal, options.developer_slot
    peripheral, model_restart = options.peripheral, options.model_restart
    watchdog_first, pwm_controller = options.watchdog_first, options.pwm_controller
    diagnostic = None
    record, localversion = identity.record, identity.localversion
    if developer_slot and not {f'CONFIG_CMDLINE="{command_line}"', 'CONFIG_CMDLINE_FORCE=y'} <= set(config.splitlines()):
        raise ValueError('The developer kernel must force its external-root arguments')
    if model_restart and 'CONFIG_K2_MODEL_RESTART=y' not in config.splitlines():
        raise ValueError('The board-specific restart setting was not applied')
    if watchdog_first and 'CONFIG_K2_WATCHDOG_FIRST=y' not in config.splitlines():
        raise ValueError('The watchdog-first restart setting was not applied')
    for setting in ('CONFIG_K2_BOARD_SUPPORT=y', 'CONFIG_ARM_APPENDED_DTB=y',
                    'CONFIG_EXTRA_FIRMWARE=""', 'CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y',
                    'CONFIG_WATCHDOG_OPEN_TIMEOUT=0', 'CONFIG_MODULES=y' if minimal or profile == 'standard' else '# CONFIG_MODULES is not set'):
        if setting not in config.splitlines():
            raise ValueError(f'Required build setting missing: {setting}')
    if profile == 'standard':
        for setting in ('CONFIG_UEVENT_HELPER=y', 'CONFIG_UEVENT_HELPER_PATH=""',
                        'CONFIG_KEXEC=y', 'CONFIG_KEXEC_CORE=y', 'CONFIG_IRQ_TIME_ACCOUNTING=y', 'CONFIG_SYN_COOKIES=y', 'CONFIG_IPV6=y',
                        'CONFIG_HOTPLUG_CPU=y', 'CONFIG_AUTO_ZRELADDR=y',
                        'CONFIG_FW_LOADER_COMPRESS=y', 'CONFIG_FW_LOADER_COMPRESS_ZSTD=y',
                        'CONFIG_CFG80211=m', 'CONFIG_BRCMFMAC=m', 'CONFIG_BRCMUTIL=m',
                        'CONFIG_SWAP=y', 'CONFIG_ZRAM=m', 'CONFIG_ZSMALLOC=m',
                        'CONFIG_ZRAM_BACKEND_LZ4=y', 'CONFIG_ZRAM_DEF_COMP_LZ4=y',
                        'CONFIG_LZ4_COMPRESS=m', 'CONFIG_VIDEO_SUNXI=y',
                        'CONFIG_VIDEO_SUNXI_CEDRUS=m', 'CONFIG_K2_G2D=m'):
            if setting not in config.splitlines():
                raise ValueError('Alpine platform kernel support missing: ' + setting)
    if profile in ('diagnostic', 'minimal-ssh'):
        spec = importlib.util.spec_from_file_location('diagnostic', ROOT / 'compatibility-check/support/prepare-diagnostic.py')
        diagnostic = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(diagnostic)
        if minimal:
            minimal_profile.check_config(config, diagnostic, localversion if record else '-k2-unlocked-minimal')
        elif diagnostic.check_config(config.encode()) != pwm_controller:
            raise ValueError('Resolved PWM restriction does not match the requested stage')
        forbidden = ('CPU_FREQ', 'K2_CPUFREQ', 'K2_PANEL',
                     'REGULATOR_PWM', 'DRM', 'MTD', 'SOUND', 'MEDIA_SUPPORT')
        if peripheral:
            forbidden = tuple(name for name in forbidden if name not in ('K2_PANEL', 'DRM', 'MEDIA_SUPPORT'))
        for symbol in forbidden:
            if any(f'CONFIG_{symbol}={value}' in config.splitlines() for value in ('y', 'm')):
                raise ValueError(f'Diagnostic profile enabled forbidden CONFIG_{symbol}')
        for symbol in ('ARCH_VIRT', 'SERIAL_AMBA_PL011_CONSOLE', 'VIRTIO_NET'):
            if f'CONFIG_{symbol}=y' not in config.splitlines():
                raise ValueError(f'Diagnostic VM validation requires CONFIG_{symbol}')
    return diagnostic


def compile_kernel(args, options, identity, obj, make, env):
    profile, minimal, maintenance = options.profile, options.minimal, options.maintenance
    expected_release = identity.expected_release
    subprocess.run(make + [f'-j{args.jobs}', 'zImage', 'scripts_dtc'] +
                   (['modules'] if minimal or profile == 'standard' else []), env=env, check=True)
    release = (obj / 'include/config/kernel.release').read_text().strip()
    if expected_release and release != expected_release:
        raise ValueError(f'Resolved kernel release {release!r} differs from {expected_release!r}')
    if maintenance and (obj / 'arch/arm/boot/zImage').stat().st_size >= 14 * 1024 * 1024:
        raise ValueError('Maintenance kernel exceeds the qualified Android boot kernel limit')
    return release


def artifact_directory(args, options, output, release):
    shared, profile, minimal = options.shared, options.profile, options.minimal
    if shared:
        artifacts = recreate_shared_artifacts(release)
    else:
        artifacts = output / 'artifacts' / args.model
        if profile == 'diagnostic':
            artifacts = artifacts / 'diagnostic'
        elif minimal:
            artifacts = artifacts / 'minimal-ssh'
        artifacts.mkdir(parents=True, exist_ok=True)
    return artifacts


def compile_device_tree(args, options, obj, artifacts, diagnostic):
    shared, profile, minimal = options.shared, options.profile, options.minimal
    pwm_controller, peripheral = options.pwm_controller, options.peripheral
    dtb = (obj if shared else artifacts) / f'{args.model}.dtb'
    dts = ROOT / 'kernel/dts' / f'{args.model}.dts'
    if profile in ('diagnostic', 'minimal-ssh'):
        # UART0 is the debug console; omit printer MCU UARTs from the first trial.
        text = dts.read_text()
        nodes = re.findall(r'(?m)^\t\t(serial@[0-9a-f]+) \{', text)
        disabled = [name for name in nodes if name != 'serial@2500000']
        text += '\n/ { soc {\n'
        text += ''.join(f'{name} {{ status = "disabled"; }};\n' for name in disabled)
        if not minimal:
            text += 'usb@4100000 { status = "okay"; dr_mode = "peripheral"; };\n'
            text += 'usb@4101000 { status = "disabled"; };\n'
            text += 'usb@4101400 { status = "disabled"; };\n'
            text += 'phy@4100400 { /delete-property/ usb0_vbus-supply; };\n'
        text += '}; };\n'
        text += '/ { beeper { status = "disabled"; }; };\n'
        if not minimal:
            text += '/ { regulator-usb0-vbus { status = "disabled"; }; };\n'
        if pwm_controller:
            text += '/ { backlight { status = "disabled"; }; '
            text += 'regulator-vdd-cpu { status = "disabled"; }; };\n'
        if peripheral:
            # Keep the boot backlight/CPU PWM state; exercise RGB scanout only.
            text += '/ { panel { /delete-property/ backlight; creality,stock-gc9503-rgb; }; };\n'
            text += '/ { soc { pinctrl@2000000 { lcd-rgb666-k2-pins { /delete-property/ drive-strength; /delete-property/ bias-disable; }; }; }; };\n'
        dts = obj / f'{args.model}-diagnostic.dts'
        dts.write_text(text)
    dtc = obj / 'scripts/dtc/dtc'
    if shared:
        tree_builder = runpy.run_path(str(ROOT / 'kernel/build/embed-device-trees.py'))
        tree_builder['embed'](dtc, dts, ROOT / 'kernel/dts/k2-pro.dts', dtb, ROOT / 'kernel/dts/k2.dts')
    else:
        compiled = subprocess.run([str(dtc), '-I', 'dts', '-O', 'dtb', '-o', str(dtb), str(dts)],
                                  check=True, capture_output=True, text=True)
        if compiled.stderr:
            raise ValueError('Device-tree compilation produced diagnostics: ' + compiled.stderr)
    if profile in ('diagnostic', 'minimal-ssh'):
        diagnostic.check_tree(dtb.read_bytes(), args.model, pwm_backlight_only=pwm_controller,
                              peripheral_drivers=peripheral, usb_host=minimal)
    return dtb


def package_kernel(options, obj, artifacts, dtb, release, minimal_profile, aic_source=None):
    shared, profile, minimal = options.shared, options.profile, options.minimal
    if minimal:
        minimal_profile.package_modules(obj, artifacts)
    elif profile == 'standard':
        spec = importlib.util.spec_from_file_location('kernel_modules', ROOT / 'kernel/build/kernel-modules.py')
        module_packager = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module_packager)
        module_packager.package_modules(obj, artifacts, aic_source=aic_source)
    kernel = obj / 'arch/arm/boot/zImage'
    shutil.copyfile(obj / '.config', artifacts / 'kernel.config')
    inputs = [Path(__file__).resolve(), ROOT / 'kernel/build/apply-kernel-support.py', ROOT / 'shared/build_cache.py']
    if shared:
        packer_path = ROOT / 'shared/boot_image.py'
        packer = runpy.run_path(str(packer_path))
        combined = packer['append_linux_tree'](kernel.read_bytes(), dtb.read_bytes())
        image = packer['android_boot_image'](combined, packer['pad_bootloader_tree'](dtb.read_bytes()),
                                            'k2-unlocked', 'console=ttyS0,115200 rootwait init=/sbin/init')
        (artifacts / f'{release}.img').write_bytes(image)
        inputs.extend((packer_path, ROOT / 'kernel/build/embed-device-trees.py'))
    else:
        shutil.copyfile(kernel, artifacts / 'zImage')
        with (artifacts / 'zImage-dtb').open('wb') as image:
            for path in (kernel, dtb):
                with path.open('rb') as stream:
                    shutil.copyfileobj(stream, image)
    return kernel, inputs


def collect_inputs(options, identity, support, inputs):
    profile, minimal, developer_slot = options.profile, options.minimal, options.developer_slot
    standard_version, record, mode = identity.standard_version, identity.record, identity.mode
    boot_spec = ROOT / 'platform/diagnostics/boot_spec.py'
    for directory in ('boot', 'configs', 'drivers', 'dts'):
        inputs.extend(sorted((ROOT / 'kernel' / directory).rglob('*')))
    inputs.extend(sorted(support.PATCH_DIRECTORY.glob('*.patch')))
    if minimal or profile == 'standard':
        inputs.append(ROOT / 'kernel/build/kernel-modules.py')
    if profile in ('diagnostic', 'minimal-ssh'):
        inputs.append(ROOT / 'compatibility-check/support/prepare-diagnostic.py')
        inputs.append(ROOT / 'compatibility-check/developer/wireless-diagnostic.py')
    if minimal:
        inputs.append(ROOT / 'kernel/validate/minimal-kernel-profile.py')
    if developer_slot:
        inputs.append(boot_spec)
    if record:
        import build_identity
        if build_identity.identity(ROOT, mode) != record:
            raise ValueError('Platform build identity changed during compilation')
        inputs.append(ROOT / 'shared/build_identity.py')



def toolchain_receipt(args, config):
    validate_c_toolchain(config)
    commands = {'gcc': args.cross_compile + 'gcc', 'assembler': args.cross_compile + 'as',
                'linker': args.cross_compile + 'ld', 'gzip': 'gzip'}
    return {
        **{name: subprocess.check_output([command, '--version'], text=True).splitlines()[0]
           for name, command in commands.items()},
        'rust': 'disabled',
        'cc_can_link': True,
        'config_sha256': hashlib.sha256(config.encode()).hexdigest(),
    }


def write_manifest(args, options, identity, artifacts, kernel, dtb, release, config, inputs, initramfs_hash, private_identity):
    shared, profile, minimal = options.shared, options.profile, options.minimal
    maintenance, developer_slot = options.maintenance, options.developer_slot
    peripheral, stock_wait = options.peripheral, options.stock_wait
    model_restart, watchdog_first = options.model_restart, options.watchdog_first
    pwm_controller = options.pwm_controller
    standard_version, record = identity.standard_version, identity.record
    boot_config = {}
    if shared:
        compression, = re.findall(r'^CONFIG_KERNEL_(GZIP|BZIP2|LZMA|XZ|LZO|LZ4|ZSTD|UNCOMPRESSED)=y$', config, re.M)
        initramfs_source = re.search(r'^CONFIG_INITRAMFS_SOURCE=(.*)$', config, re.M)
        boot_config['boot_config'] = {
            'compression': compression.lower(),
            'initramfs_source': json.loads(initramfs_source[1]) if initramfs_source else '',
        }
    manifest = {
        **boot_config,
        **(record or {}),
        **({'kernel_version': standard_version} if standard_version else {}),
        'schema': 1, 'model': 'shared' if shared else args.model, 'profile': profile, 'linux': VERSION,
        **({'models': list(MODELS), 'device_trees': list(DEVICE_TREES),
            'boot_image': f'{release}.img',
            'zimage_sha256': sha256(kernel), 'dtb_sha256': sha256(dtb)} if shared else {}),
        'diagnostic_peripherals': peripheral,
        **({'developer_slot': developer_slot} if developer_slot else {}),
        'stock_watchdog_wait_probe': stock_wait,
        'watchdog_first_restart_probe': watchdog_first,
        'restart_policy': ('device-tree' if shared else
                           'watchdog-first' if watchdog_first or (model_restart and args.model == 'k2-plus')
                           else 'firmware-first'),
        'restart_policy_from_device_tree': model_restart,
        'diagnostic_panel_profile': 'stock-1.1.8.0-gc9503-rgb' if peripheral else None,
        'diagnostic_pwm_stage': 'controller-only' if pwm_controller else 'disabled',
        'source_archive_sha256': ARCHIVE_SHA256,
        'module_release': release if minimal or profile == 'standard' else None,
        'compiler': subprocess.check_output([args.cross_compile + 'gcc', '-dumpfullversion'], text=True).strip(),
        'build_toolchain': toolchain_receipt(args, config),
        'status': 'experimental-offline-only',
        'initramfs_sha256': initramfs_hash,
        'maintenance_entry': bool(maintenance),
        'contains_printer_identity': private_identity,
        'inputs': {str(path.relative_to(ROOT)): sha256(path) for path in inputs if path.is_file()},
        'files': {path.name: sha256(path) for path in sorted(artifacts.iterdir())
                  if path.is_file() and path.name != 'manifest.json'},
    }
    (artifacts / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')


def build(args):
    options = select_profile(args)
    if getattr(args, 'aic_source', None) and (not options.shared or options.profile != 'standard'):
        raise ValueError('AIC modules require the standard shared kernel')
    identity = select_identity(args, options)
    output, source, support, obj = prepare_sources(args, options.shared)
    minimal_profile, command_line = configure_base(obj, options)
    if options.pwm_controller:
        configure_pwm(obj)
    if options.peripheral:
        configure_peripherals(obj, options.minimal)
    initramfs_hash, private_identity = configure_initramfs(args, options, identity, source, obj, output)
    make, env = kernel_make(args, source, obj)
    config = (obj / '.config').read_text()
    diagnostic = validate_configuration(config, options, identity, minimal_profile, command_line)
    release = compile_kernel(args, options, identity, obj, make, env)
    if (obj / '.config').read_text() != config:
        raise ValueError('Resolved kernel configuration changed during compilation')
    artifacts = artifact_directory(args, options, output, release)
    dtb = compile_device_tree(args, options, obj, artifacts, diagnostic)
    aic = getattr(args, 'aic_source', None)
    kernel, inputs = package_kernel(options, obj, artifacts, dtb, release, minimal_profile, aic)
    if (obj / '.config').read_text() != config:
        raise ValueError('Resolved kernel configuration changed during module packaging')
    if aic is not None:
        inputs.extend(ROOT / 'kernel/external/aic8800' / name for name in ('build.sh', 'linux-6.18.patch'))
    collect_inputs(options, identity, support, inputs)
    write_manifest(args, options, identity, artifacts, kernel, dtb, release, config, inputs,
                   initramfs_hash, private_identity)
    print(f'Built kernel artifacts in {artifacts}.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-mode', choices=('candidate', 'release'),
                        help='Use the tracked Platform VERSION for the build identity')
    parser.add_argument('--profile', choices=('standard', 'diagnostic', 'minimal-ssh'), default='standard')
    developer = parser.add_mutually_exclusive_group()
    developer.add_argument('--developer-slot', choices=('A', 'B'), help='Force the developer kernel to the candidate root and init')
    developer.add_argument('--developer-slot-b', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--stock-watchdog-wait-probe', action='store_true',
                        help='Plus diagnostic-only stock-style reset wait; not a production default')
    parser.add_argument('--watchdog-first-restart-probe', action='store_true',
                        help='K2 Plus developer or peripheral diagnostic test with the watchdog first')
    parser.add_argument('--initramfs', type=Path, help='Userspace newc archive for diagnostic builds')
    parser.add_argument('--maintenance-initramfs', type=Path,
                        help='Embed the Platform maintenance entry in a Plus standard kernel')
    parser.add_argument('--peripheral-drivers', action='store_true',
                        help='Plus diagnostic or minimal batch: guarded RGB display, evdev and UVC; no PWM consumers')
    parser.add_argument('--backlight-pwm-controller', action='store_true',
                        help='Plus diagnostic only: restrict PWM to channel 5 and disable both consumers')
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--model', choices=MODELS)
    target.add_argument('--shared', action='store_true', help='Build one boot image for K2 Plus, K2 Pro and K2')
    parser.set_defaults(model='k2-plus')
    parser.add_argument('--aic-source', type=Path, help='Pinned AIC source checkout for optional SDIO modules')
    parser.add_argument('--source-archive', type=Path, default=ROOT / 'work/cache' / f'linux-{VERSION}.tar.xz')
    parser.add_argument('--fetch', action='store_true', help='Download the pinned source archive when missing')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--reuse', action='store_true', help='Reuse this script\'s matching source/build cache')
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--cross-compile', default='arm-linux-gnueabihf-')
    args = parser.parse_args()
    try:
        if args.fetch:
            args.source_archive.parent.mkdir(parents=True, exist_ok=True)
            cached({
                'file': args.source_archive.name,
                'url': f'https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-{VERSION}.tar.xz',
                'sha256': ARCHIVE_SHA256,
            }, args.source_archive.parent, True)
        build(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Build failed: {error}\n')


if __name__ == '__main__':
    main()
