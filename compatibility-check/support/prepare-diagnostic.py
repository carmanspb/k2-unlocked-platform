#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Assemble a local persistent-log diagnostic boot image; never installs or flashes."""
import argparse
from collections import namedtuple
import gzip
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import stat
import struct
import zlib

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('android_boot', ROOT / 'shared/boot_image.py')
android = importlib.util.module_from_spec(spec)
spec.loader.exec_module(android)
LIMIT = android.LIMIT
PAGE = android.PAGE
FDT_FIXUP_PADDING = android.FDT_FIXUP_PADDING
BOOTLOADER_FDT_ADDRESS = android.BOOTLOADER_FDT_ADDRESS
append_linux_tree = android.append_linux_tree
pad_bootloader_tree = android.pad_bootloader_tree
checked_command_line = android.checked_command_line
FORBIDDEN = ('MTD', 'CPU_FREQ', 'K2_CPUFREQ', 'K2_PANEL',
             'REGULATOR_PWM', 'DRM', 'SOUND', 'MEDIA_SUPPORT', 'DEVMEM', 'DEVPORT',
             'NVMEM_SYSFS', 'MODULES', 'REGULATOR_SUN20I', 'INPUT_EVDEV', 'INPUT_UINPUT',
             'I2C_CHARDEV', 'I2C_MUX', 'I2C_HID', 'MOUSE_PS2_SMBUS', 'MOUSE_PS2_SYNAPTICS_SMBUS', 'BRCMFMAC_USB',
             'BRCMFMAC_PCIE', 'CRYPTO_DEV_ALLWINNER', 'FW_LOADER_USER_HELPER',
             'CPU_THERMAL', 'DEVFREQ_THERMAL', 'THERMAL_EMULATION',
             'BACKLIGHT_CLASS_DEVICE', 'LEDS_PWM', 'SENSORS_PWM_FAN', 'INPUT_PWM_BEEPER', 'INPUT_GPIO_BEEPER', 'INPUT_PWM_VIBRA',
             'RTC_NVMEM', 'RTC_HCTOSYS', 'RTC_SYSTOHC', 'RTC_INTF_DEV', 'RTC_INTF_PROC', 'WATCHDOG_NOWAYOUT')
REQUIRED = ('K2_BOARD_SUPPORT', 'BLK_DEV_INITRD', 'ARM_APPENDED_DTB', 'IKCONFIG',
            'USB_CONFIGFS', 'USB_CONFIGFS_SERIAL', 'USB_CONFIGFS_F_FS', 'NETCONSOLE', 'CMDLINE_EXTEND',
            'INITRAMFS_COMPRESSION_NONE', 'BLOCK', 'MMC', 'MMC_BLOCK', 'MMC_SUNXI',
            'EXT4_FS', 'EFI_PARTITION', 'VIRTIO_BLK', 'POWER_SUPPLY', 'EXTCON',
            'NOP_USB_XCEIV', 'PHY_SUN4I_USB', 'USB_MUSB_SUNXI', 'FILE_LOCKING', 'NVMEM', 'NVMEM_SUNXI_SID',
            'CFG80211', 'BRCMFMAC', 'BRCMFMAC_SDIO', 'I2C', 'I2C_MV64XXX',
            'INPUT_TOUCHSCREEN', 'TOUCHSCREEN_GOODIX', 'THERMAL', 'THERMAL_OF', 'SUN8I_THERMAL',
            'RTC_CLASS', 'RTC_DRV_SUN6I', 'RTC_INTF_SYSFS', 'WATCHDOG', 'SUNXI_WATCHDOG', 'WATCHDOG_SYSFS', 'WATCHDOG_HANDLE_BOOT_ENABLED')
APPLETS = ('ash', 'cat', 'dmesg', 'echo', 'grep', 'head', 'httpd', 'ifconfig', 'ln', 'mkdir', 'modprobe',
           'mount', 'printf', 'route', 'sh', 'sleep', 'tee', 'test', 'tr', 'udhcpc', 'uname', 'wc', 'timeout', 'reboot', 'setsid', 'rm', 'nslookup', 'wget')
CMDLINE = 'console=ttyS0,115200 rdinit=/init init=/k2-diagnostic-no-fallback loglevel=7 panic=0'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def checked_file(folder, manifest, name):
    # Only explicitly named inputs may be consumed from artifact directories.
    data = (folder / name).read_bytes()
    if manifest['files'].get(name) != sha(data):
        raise ValueError(f'Artifact checksum mismatch: {name}')
    return data


def check_config(data):
    text = data.decode()
    settings = dict(re.findall(r'^CONFIG_(\w+)=(.*)$', text, re.M))
    if settings.get('WATCHDOG_OPEN_TIMEOUT') != '0':
        raise ValueError('Diagnostic boot watchdog handling must not expire before userspace opens it')
    peripheral = settings.get('K2_PERIPHERAL_DIAGNOSTICS') == 'y'
    pwm_stage = settings.get('K2_PWM_BACKLIGHT_ONLY') == 'y'
    if peripheral:
        required = ('DRM', 'DRM_SUN4I', 'DRM_SUN8I_MIXER', 'DRM_PANEL', 'K2_PANEL',
                    'INPUT_EVDEV', 'INPUT_UINPUT', 'MEDIA_SUPPORT', 'VIDEO_DEV', 'USB_VIDEO_CLASS')
        if not pwm_stage or any(settings.get(key) != 'y' for key in required):
            raise ValueError('Peripheral batch requires all guarded display/input/UVC components')
        forbidden_peripherals = ('DRM_SUN4I_HDMI', 'DRM_SUN4I_BACKEND', 'DRM_SUN6I_DSI', 'DRM_SUN8I_DW_HDMI',
                                'MEDIA_SUBDRV_AUTOSELECT', 'MEDIA_PLATFORM_SUPPORT', 'MEDIA_TEST_SUPPORT', 'VIDEO_CAMERA_SENSOR', 'VIDEO_CAMERA_LENS', 'VIDEO_V4L2_SUBDEV_API',
                                'DRM_SIMPLEDRM', 'BACKLIGHT_PWM', 'INPUT_JOYDEV', 'INPUT_MOUSEDEV')
        if any(settings.get(key) in ('y', 'm') for key in forbidden_peripherals):
            raise ValueError('Unrelated peripheral driver enabled in restricted batch')
    pwm_keys = ('PWM', 'K2_PWM', 'K2_PWM_BACKLIGHT_ONLY')
    if any(settings.get(key) in ('y', 'm') for key in pwm_keys):
        if not all(settings.get(key) == 'y' for key in pwm_keys):
            raise ValueError('Diagnostic PWM requires the complete channel-5-only restriction')
    if any(key.startswith('PWM_') and value in ('y', 'm')
           for key, value in settings.items()):
        raise ValueError('Other PWM drivers and userspace/debug PWM interfaces are forbidden')
    for key in FORBIDDEN:
        if peripheral and key in ('K2_PANEL', 'DRM', 'MEDIA_SUPPORT', 'INPUT_EVDEV', 'INPUT_UINPUT'):
            continue
        if settings.get(key) in ('y', 'm'):
            raise ValueError(f'Diagnostic kernel enabled CONFIG_{key}')
    for key in REQUIRED:
        if settings.get(key) != 'y':
            raise ValueError(f'Diagnostic kernel requires CONFIG_{key}')
    if any(key.startswith('TOUCHSCREEN_') and key != 'TOUCHSCREEN_GOODIX' and value in ('y', 'm')
           for key, value in settings.items()):
        raise ValueError('Diagnostic touch support permits only the audited Goodix driver')
    if any(key.startswith('RTC_DRV_') and key != 'RTC_DRV_SUN6I' and value in ('y', 'm')
           for key, value in settings.items()):
        raise ValueError('Diagnostic RTC support permits only the audited sun6i driver')
    for token in ('rdinit=/init', 'init=/k2-diagnostic-no-fallback', 'panic=0', 'clk_ignore_unused', 'pd_ignore_unused', 'regulator_ignore_unused'):
        if token not in settings.get('CMDLINE', '').strip('"').split():
            raise ValueError(f'Diagnostic kernel requires built-in boot argument {token}')
    if settings.get('EXTRA_FIRMWARE', '""') != '""':
        raise ValueError('CONFIG_EXTRA_FIRMWARE must be empty; use the explicit private bundle')
    if settings.get('INITRAMFS_SOURCE') != '"k2-diagnostic/initramfs.cpio"':
        raise ValueError('Expected a built-in diagnostic initramfs')
    return pwm_stage


def embedded_config(image):
    candidates = [image]
    for match in re.finditer(b'\x1f\x8b\x08', image):
        try:
            candidates.append(zlib.decompress(image[match.start():], 16 + zlib.MAX_WBITS))
        except zlib.error:
            continue
    for data in candidates:
        start = data.find(b'IKCFG_ST')
        end = data.find(b'IKCFG_ED', start + 8)
        if start >= 0 and end > start:
            return gzip.decompress(data[start + 8:end])
    raise ValueError('No readable embedded kernel configuration')


def check_static_arm(data):
    if len(data) < 52 or data[:7] != b'\x7fELF\x01\x01\x01' or struct.unpack_from('<H', data, 18)[0] != 40:
        raise ValueError('Userspace must be little-endian ARM ELF32')
    offset = struct.unpack_from('<I', data, 28)[0]
    size, count = struct.unpack_from('<HH', data, 42)
    if size != 32 or not count or offset + size * count > len(data):
        raise ValueError('Invalid ARM program headers')
    for index in range(count):
        if struct.unpack_from('<I', data, offset + size * index)[0] == 3:
            raise ValueError('Dynamic userspace is forbidden in the diagnostic initramfs')


def check_slot_logger(data):
    check_static_arm(data)
    if b'slotlog-test-payload-flushed' in data:
        raise ValueError('Fault-injected slot logger is forbidden in diagnostic packages')


def check_watchdog_tree(properties):
    """Pin the reviewed reset device, without enabling the reserved second WDT."""
    node = '/soc/watchdog@20500a0'
    expected = {'compatible': b'allwinner,sun20i-d1-wdt-reset\0allwinner,sun20i-d1-wdt\0',
                'reg': struct.pack('>2I', 0x020500a0, 0x20),
                'clock-names': b'hosc\0losc\0', 'status': b'okay\0',
                'interrupts': struct.pack('>3I', 0, 63, 4)}
    if any(properties.get((node, name)) != value for name, value in expected.items()):
        raise ValueError('Diagnostic watchdog reset description differs from the reviewed device')
    if properties.get(('/soc/watchdog@1700400', 'status')) not in (b'reserved\0', b'disabled\0'):
        raise ValueError('The reserved secondary watchdog must remain unavailable')


def check_touch_tree(properties):
    """Constrain the GPIO reset path and exclude Goodix firmware/config uploads."""
    expected = '/soc/i2c@2502c00/touchscreen@14'
    clients = [path for (path, name), value in properties.items() if name == 'compatible'
               and any(item.startswith(b'goodix,') for item in value.split(b'\0'))]
    for path in clients:
        if path != expected or properties[path, 'compatible'] != b'goodix,gt911\0':
            raise ValueError('Unexpected Goodix diagnostic client')
        if any(node.startswith(path) and name in ('firmware-name', 'goodix,config-name')
               for node, name in properties):
            raise ValueError('Diagnostic touch firmware/config upload requests are forbidden')
        if properties.get((path, 'reg')) != struct.pack('>I', 0x14):
            raise ValueError('Unexpected diagnostic touch address')
        refs = []
        for name, pin in [('reset-gpios', 14), ('irq-gpios', 15)]:
            data = properties.get((path, name), b'')
            if len(data) != 16 or struct.unpack('>4I', data)[1:] != (4, pin, 0):
                raise ValueError('Diagnostic touch reset/IRQ GPIO differs from the audited pins')
            refs.append(data[:4])
        if refs[0] != refs[1] or properties.get((path, 'interrupt-parent')) != refs[0]:
            raise ValueError('Diagnostic touch GPIO/IRQ provider mismatch')
        gpio = [node for (node, name), value in properties.items() if name == 'phandle' and value == refs[0]]
        if (len(gpio) != 1 or gpio[0] != '/soc/pinctrl@2000000' or
                properties.get((gpio[0], 'reg')) != struct.pack('>2I', 0x2000000, 0x800) or
                properties.get((gpio[0], 'compatible')) != b'allwinner,sun20i-d1-pinctrl\0' or
                (gpio[0], 'gpio-controller') not in properties):
            raise ValueError('Unexpected diagnostic touch GPIO provider')
        if properties.get((path, 'interrupts')) != struct.pack('>3I', 4, 15, 2):
            raise ValueError('Unexpected diagnostic touch IRQ')
        supply = properties.get((path, 'AVDD28-supply'))
        if supply is None or properties.get((path, 'VDDIO-supply')) != supply:
            raise ValueError('Unexpected diagnostic touch supplies')
        regulators = [node for (node, name), value in properties.items() if name == 'phandle' and value == supply]
        if len(regulators) != 1:
            raise ValueError('Ambiguous diagnostic touch supply')
        reg = regulators[0]
        if (properties.get((reg, 'compatible')) != b'regulator-fixed\0' or
                any((reg, key) in properties for key in ('gpio', 'gpios')) or
                any(properties.get((reg, key)) != struct.pack('>I', 3300000)
                    for key in ('regulator-min-microvolt', 'regulator-max-microvolt'))):
            raise ValueError('Diagnostic touch requires an unswitched fixed 3.3V supply')


def check_pwm_clock(pwm, properties, require, provider):
    require(pwm, 'compatible', b'allwinner,sun20i-d1-pwm\0')
    require(pwm, 'status', b'okay\0')
    require(pwm, 'reg', struct.pack('>2I', 0x2000c00, 0x400))
    require(pwm, '#pwm-cells', struct.pack('>I', 3))
    require(pwm, 'clock-names', b'mod\0bus\0')
    clocks = properties.get((pwm, 'clocks'), b'')
    if len(clocks) != 12:
        raise ValueError('Unexpected restricted PWM clocks')
    mod, bus, clock_id = struct.unpack('>3I', clocks)
    fixed = provider(struct.pack('>I', mod))
    ccu = provider(struct.pack('>I', bus))
    require(fixed, 'compatible', b'fixed-clock\0')
    require(fixed, '#clock-cells', struct.pack('>I', 0))
    require(fixed, 'clock-frequency', struct.pack('>I', 24000000))
    if ccu != '/soc/clock-controller@2001000' or clock_id != 45:
        raise ValueError('Unexpected restricted PWM bus clock')
    require(ccu, 'compatible', b'allwinner,sun20i-d1-ccu\0')
    require(ccu, 'reg', struct.pack('>2I', 0x2001000, 0x1000))
    require(pwm, 'resets', struct.pack('>2I', bus, 13))


def check_pwm_pins(pwm, properties, require, provider):
    require(pwm, 'pinctrl-names', b'default\0')
    pins_ref = properties.get((pwm, 'pinctrl-0'), b'')
    if len(pins_ref) != 4:
        raise ValueError('Restricted PWM requires one pin group')
    pins = provider(pins_ref)
    if not pins.startswith('/soc/pinctrl@2000000/'):
        raise ValueError('Unexpected restricted PWM pin controller')
    gpio = '/soc/pinctrl@2000000'
    require(gpio, 'compatible', b'allwinner,sun20i-d1-pinctrl\0')
    require(gpio, 'reg', struct.pack('>2I', 0x2000000, 0x800))
    supply_ref = properties.get((gpio, 'vcc-pf-supply'), b'')
    if len(supply_ref) != 4:
        raise ValueError('Restricted PWM needs the fixed PF-bank supply')
    supply = provider(supply_ref)
    require(supply, 'compatible', b'regulator-fixed\0')
    for name in ('regulator-min-microvolt', 'regulator-max-microvolt'):
        require(supply, name, struct.pack('>I', 1800000))
    supply_allowed = {'compatible', 'regulator-name', 'regulator-min-microvolt',
                      'regulator-max-microvolt', 'regulator-always-on',
                      'regulator-boot-on', 'phandle'}
    if any((path == supply and name not in supply_allowed) or
           path.startswith(supply + '/') for path, name in properties):
        raise ValueError('Restricted PWM supply must be unswitched and fixed')
    require(pins, 'pins', b'PF6\0')
    require(pins, 'function', b'pwm5\0')
    if any(path == pins and name not in ('pins', 'function', 'phandle')
           for path, name in properties):
        raise ValueError('Extra restricted PWM pin configuration')


def check_backlight_pwm_tree(properties, model):
    """Constrain controller-only PWM bring-up; no consumer may bind yet."""
    if model != 'k2-plus':
        raise ValueError('Restricted backlight PWM is qualified only for K2 Plus')
    pwm = '/soc/pwm@2000c00'

    def require(path, name, expected):
        if properties.get((path, name)) != expected:
            raise ValueError('Restricted PWM wiring mismatch: ' + path + '/' + name)

    def provider(reference):
        matches = [path for (path, name), value in properties.items()
                   if name == 'phandle' and value == reference]
        if len(matches) != 1:
            raise ValueError('Ambiguous restricted PWM provider')
        return matches[0]

    check_pwm_clock(pwm, properties, require, provider)
    check_pwm_pins(pwm, properties, require, provider)
    allowed = {'compatible', 'status', 'reg', 'clocks', 'clock-names', 'resets',
               '#pwm-cells', 'pinctrl-names', 'pinctrl-0', 'phandle'}
    if any(path == pwm and name not in allowed for path, name in properties):
        raise ValueError('Extra restricted PWM controller configuration')
    for path in ('/backlight', '/regulator-vdd-cpu'):
        require(path, 'status', b'disabled\0')
    for (path, name), value in properties.items():
        if name == 'pwms' and properties.get((path, 'status')) != b'disabled\0':
            raise ValueError('PWM consumers must stay disabled in controller-only diagnostics')


def check_peripheral_tree(properties, model):
    if model != 'k2-plus':
        raise ValueError('Peripheral batch wiring is supported only on K2 Plus')
    panel = '/panel'
    if properties.get((panel, 'compatible')) != b'creality,k2plus-panel\0' or (panel, 'backlight') in properties:
        raise ValueError('RGB diagnostic panel must preserve boot backlight state')
    reference = properties.get((panel, 'power-supply'))
    supplies = [path for (path, name), value in properties.items() if name == 'phandle' and value == reference]
    if len(supplies) != 1:
        raise ValueError('Ambiguous panel supply')
    supply = supplies[0]
    if properties.get((supply, 'compatible')) != b'regulator-fixed\0':
        raise ValueError('Panel supply must be fixed')
    for name in ('regulator-min-microvolt', 'regulator-max-microvolt'):
        if properties.get((supply, name)) != struct.pack('>I', 3300000):
            raise ValueError('Panel supply must remain fixed at stock 3.3 V')
    if any((supply, name) in properties for name in ('gpio', 'gpios', 'pwms')):
        raise ValueError('Diagnostic panel supply must not control GPIOs or PWM')
    if properties.get((panel, 'creality,stock-gc9503-rgb')) != b'':
        raise ValueError('Peripheral panel must select the stock GC9503 variant')
    expected = {'reset-gpios': (4, 13, 0), 'spi-scl-gpios': (1, 11, 0),
                'spi-sda-gpios': (1, 10, 0), 'spi-cs-gpios': (1, 12, 0), 'aux-gpios': (1, 9, 0)}
    references = set()
    for name, cells in expected.items():
        value = properties.get((panel, name), b'')
        if len(value) != 16 or value[4:] != struct.pack('>3I', *cells):
            raise ValueError('Unqualified panel GPIO: ' + name)
        references.add(value[:4])
    if len(references) != 1:
        raise ValueError('Panel GPIO provider mismatch')
    provider = [path for (path, name), value in properties.items() if name == 'phandle' and value in references]
    if provider != ['/soc/pinctrl@2000000']:
        raise ValueError('Unqualified panel GPIO controller')
    lcd_pins = '/soc/pinctrl@2000000/lcd-rgb666-k2-pins'
    if properties.get((lcd_pins, 'function')) != b'lcd0\0' or any((lcd_pins, name) in properties for name in ('drive-strength', 'bias-disable', 'bias-pull-up', 'bias-pull-down')):
        raise ValueError('Diagnostic RGB pins must preserve boot drive and bias settings')
    pins = properties.get((lcd_pins, 'pins'), b'').split(b'\0')
    if set(pins) - {b''} != {('PD' + str(n)).encode() for n in (0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21)}:
        raise ValueError('Unqualified RGB pin set')


def read_tree_properties(data):
    if len(data) < 40:
        raise ValueError('Truncated device tree')
    header = struct.unpack_from('>10I', data)
    magic, total, offset, strings_offset = header[:4]
    if magic != 0xd00dfeed or total != len(data):
        raise ValueError('Invalid device-tree header')
    limit = offset + header[9]
    strings = data[strings_offset:strings_offset + header[8]]
    if limit > len(data) or len(strings) != header[8]:
        raise ValueError('Invalid device-tree bounds')
    stack, properties, nodes = [], {}, set()
    ended = False
    while offset < limit:
        token = struct.unpack_from('>I', data, offset)[0]
        offset += 4
        if token == 1:
            end = data.index(0, offset, limit)
            stack.append(data[offset:end].decode())
            nodes.add('/'.join(stack) or '/')
            offset = (end + 4) & ~3
        elif token == 2:
            if not stack:
                raise ValueError('Unbalanced device tree')
            stack.pop()
        elif token == 3:
            length, index = struct.unpack_from('>II', data, offset)
            offset += 8
            if not stack or offset + length > limit or index >= len(strings):
                raise ValueError('Invalid device-tree property')
            name = strings[index:strings.index(0, index)].decode()
            path = '/'.join(stack) or '/'
            properties[path, name] = data[offset:offset + length]
            offset = (offset + length + 3) & ~3
        elif token == 9:
            if stack:
                raise ValueError('Unbalanced device tree')
            ended = True
            break
        elif token != 4:
            raise ValueError('Invalid device-tree token')
    if not ended:
        raise ValueError('Device tree has no end token')
    return properties, nodes


def check_usb_tree(properties, nodes, model, usb_host):
    if usb_host:
        if model != 'k2-plus' or properties.get(('/soc/usb@4100000', 'status')) != b'disabled\0':
            raise ValueError('Minimal Linux permits only the Plus host-mode wiring')
        for path in ('/soc/usb@4101000', '/soc/usb@4101400'):
            if properties.get((path, 'status')) != b'okay\0':
                raise ValueError('Minimal Linux must retain both USB0 host controllers')
        supply = '/regulator-usb0-vbus'
        controller = properties.get(('/soc/pinctrl@2000000', 'phandle'), b'')
        if (not controller or properties.get((supply, 'gpio')) != controller + struct.pack('>III', 5, 3, 0) or
                properties.get((supply, 'regulator-min-microvolt')) != struct.pack('>I', 5000000) or
                properties.get((supply, 'regulator-max-microvolt')) != struct.pack('>I', 5000000) or
                properties.get((supply, 'status'), b'okay\0') != b'okay\0' or
                not properties.get((supply, 'phandle')) or
                properties.get(('/soc/phy@4100400', 'usb0_vbus-supply')) != properties[(supply, 'phandle')]):
            raise ValueError('Unexpected Plus USB0 host supply wiring')
    else:
        if properties.get(('/soc/usb@4100000', 'status')) != b'okay\0' or properties.get(('/soc/usb@4100000', 'dr_mode')) != b'peripheral\0':
            raise ValueError('Diagnostic USB0 must be enabled in peripheral mode')
        for path in ('/soc/usb@4101000', '/soc/usb@4101400', '/regulator-usb0-vbus'):
            if path in nodes and properties.get((path, 'status')) != b'disabled\0':
                raise ValueError('Diagnostic USB0 host controllers and VBUS source must be disabled')
        if ('/soc/phy@4100400', 'usb0_vbus-supply') in properties:
            raise ValueError('Diagnostic USB0 must not drive host VBUS')


def check_tree(data, model, *, pwm_backlight_only=False, peripheral_drivers=False, usb_host=False):
    """Check the compiled tree, including disabled printer MCU UARTs."""
    properties, nodes = read_tree_properties(data)
    check_touch_tree(properties)
    check_watchdog_tree(properties)
    if '/beeper' in nodes and properties.get(('/beeper', 'status')) != b'disabled\0':
        raise ValueError('Beeper must stay disabled in diagnostic tree')
    if pwm_backlight_only:
        check_backlight_pwm_tree(properties, model)
    if peripheral_drivers:
        check_peripheral_tree(properties, model)
    compatible = properties.get(('/', 'compatible'), b'').split(b'\0')
    wanted = {'k2-plus': b'creality,k2plus', 'k2-pro': b'creality,k2pro'}[model]
    if wanted not in compatible:
        raise ValueError('Device tree does not match the selected model')
    check_usb_tree(properties, nodes, model, usb_host)
    for (path, name), value in properties.items():
        if path.startswith('/soc/serial@') and name == 'compatible':
            if path != '/soc/serial@2500000' and properties.get((path, 'status')) != b'disabled\0':
                raise ValueError('Printer MCU UART enabled in diagnostic tree')


def cpio(entries):
    output = bytearray()
    for inode, (name, mode, data, major, minor) in enumerate(entries + [('TRAILER!!!', 0, b'', 0, 0)], 1):
        encoded = name.encode() + b'\0'
        fields = [inode, mode, 0, 0, 2 if stat.S_ISDIR(mode) else 1, 0, len(data),
                  0, 0, major, minor, len(encoded), 0]
        output += b'070701' + ''.join(f'{value:08x}' for value in fields).encode() + encoded
        output += b'\0' * (-len(output) % 4)
        output += data
        output += b'\0' * (-len(output) % 4)
    output += b'\0' * (-len(output) % 512)
    return bytes(output)


def wireless_tools():
    spec = importlib.util.spec_from_file_location('wireless', ROOT / 'compatibility-check/developer/wireless-diagnostic.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def query_tools():
    spec = importlib.util.spec_from_file_location('query', ROOT / 'compatibility-check/developer/build-iw.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def operator_tools():
    spec = importlib.util.spec_from_file_location('operator_diagnostic', ROOT / 'compatibility-check/developer/operator-diagnostic.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def add_wireless_entries(entries, wireless, query):
    if wireless is not None:
        entries += [(name, stat.S_IFDIR | 0o700, b'', 0, 0)
                    for name in ('lib', 'lib/firmware', 'lib/firmware/brcm')]
        entries += [(name, stat.S_IFREG | 0o600, data, 0, 0) for name, data in
                    [('lib/firmware/brcm/brcmfmac43456-sdio.bin', wireless['firmware']),
                     ('lib/firmware/brcm/brcmfmac43456-sdio.txt', wireless['nvram']),
                     ('wireless.expected-mac', (wireless['mac'] + '\n').encode())]]
    if query is not None:
        check_static_arm(query['binary'])
        entries.append(('bin/iw', stat.S_IFREG | 0o755, query['binary'], 0, 0))
        entries.append(('wireless-regulatory', stat.S_IFREG | 0o700,
                        (ROOT / 'compatibility-check/runtime/diagnostic/wireless-regulatory').read_bytes(), 0, 0))
        # brcmf_vndr_dcmd_hdr: GET_VAR=262, bounded reply, offset=20, set=0.
        # This fixed ABI is native little-endian on the qualified ARM target.
        for name, length in [('country', 12), ('clmver', 512)]:
            request = struct.pack('<5I', 262, length, 20, 0, 0) + name.encode() + b'\0'
            entries.append(('wireless-' + name + '.get', stat.S_IFREG | 0o400, request, 0, 0))


def add_operator_entries(entries, operator, wireless, query, peripherals, slot_logger):
    if operator is not None:
        if wireless is None or query is None or peripherals is None or slot_logger is None:
            raise ValueError('Operator checks require private wireless, query, peripheral and slot-log inputs')
        check_static_arm(operator['input_binary'])
        entries += [(name, stat.S_IFDIR | 0o700, b'', 0, 0) for name in ('operator', 'operator/lib', 'etc')]
        if operator.get('static'):
            entries.append(('operator/static-supplicant', stat.S_IFREG | 0o400, b'WPA2-PSK-only\n', 0, 0))
        entries += [('operator/' + name, stat.S_IFREG | 0o700, data, 0, 0)
                    for name, data in sorted(operator['files'].items())]
        entries += [('bin/k2-network-input', stat.S_IFREG | 0o700, operator['input_binary'], 0, 0),
                    ('operator-checks.enabled', stat.S_IFREG | 0o400, b'development-only\n', 0, 0)]
        entries += [(name, stat.S_IFREG | 0o700, (ROOT / 'compatibility-check/runtime/diagnostic' / name).read_bytes(), 0, 0)
                    for name in ('network-check', 'network-dhcp')]


def ramdisk(busybox, logger, slot_logger=None, wireless=None, query=None, peripherals=None, operator=None, watchdog=None):
    if query is not None and wireless is None:
        raise ValueError('Capability queries require private wireless inputs')
    entries = [(name, stat.S_IFDIR | 0o755, b'', 0, 0)
               for name in ('bin', 'dev', 'proc', 'sys', 'run', 'persist')]
    entries += [('dev/console', stat.S_IFCHR | 0o600, b'', 5, 1),
                ('bin/busybox', stat.S_IFREG | 0o755, busybox, 0, 0),
                ('bin/k2-persist', stat.S_IFREG | 0o755, logger, 0, 0)]
    if peripherals is not None:
        check_static_arm(peripherals)
        entries.append(('bin/k2-peripherals', stat.S_IFREG | 0o755, peripherals, 0, 0))
    if slot_logger is not None:
        entries.append(('bin/k2-slotlog', stat.S_IFREG | 0o755, slot_logger, 0, 0))
    if watchdog is not None:
        if slot_logger is None or peripherals is None or operator is not None:
            raise ValueError('Watchdog expiry requires a no-USB peripheral/logging build')
        check_static_arm(watchdog)
        entries += [('bin/k2-watchdog-expiry', stat.S_IFREG | 0o700, watchdog, 0, 0),
                    ('watchdog-expiry', stat.S_IFREG | 0o700, (ROOT/'compatibility-check/runtime/diagnostic/watchdog-expiry').read_bytes(), 0, 0)]
    entries += [('bin/' + name, stat.S_IFLNK | 0o777, b'busybox', 0, 0) for name in APPLETS]
    entries += [(name, stat.S_IFREG | 0o755, (ROOT / 'compatibility-check/runtime/diagnostic' / name).read_bytes(), 0, 0)
                for name in ('init', 'dhcp', 'usb', 'watchdog-status', 'emergency-restart')]
    add_wireless_entries(entries, wireless, query)
    add_operator_entries(entries, operator, wireless, query, peripherals, slot_logger)
    archive = cpio(entries)
    buffer = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=buffer, mtime=0) as stream:
        stream.write(archive)
    return archive, buffer.getvalue()


def restart_flag(probe):
    if probe is True:
        probe = 'emergency'
    if probe is False or probe is None:
        return ''
    if probe not in ('emergency', 'watchdog-expiry'):
        raise ValueError('Unknown diagnostic restart method')
    return ' k2_restart_probe=' + probe


def appended_tree_layout(data):
    if len(data) < 40:
        raise ValueError('Truncated appended tree')
    header = list(struct.unpack_from('>10I', data))
    magic, total, start, strings_start = header[:4]
    end = start + header[9]
    strings_end = strings_start + header[8]
    if (magic != 0xd00dfeed or total != len(data) or start < 40 or
            not start <= end <= strings_start <= strings_end <= len(data)):
        raise ValueError('Invalid appended-tree bounds')
    reservation = header[4]
    if reservation < 40 or reservation % 8:
        raise ValueError('Invalid reservation-map offset')
    while reservation + 16 <= start:
        if data[reservation:reservation + 16] == bytes(16):
            break
        reservation += 16
    else:
        raise ValueError('Unterminated reservation map')
    strings = data[strings_start:strings_end]
    return header, start, end, strings_start, strings_end, strings


def find_chosen_bootargs(data, start, end, strings):
    stack, chosen_end, argument, ended = [], None, None, False
    offset = start
    while offset + 4 <= end:
        tag = offset
        token = struct.unpack_from('>I', data, offset)[0]
        offset += 4
        if token == 1:
            stop = data.index(0, offset, end)
            stack.append(data[offset:stop].decode())
            offset = (stop + 4) & ~3
        elif token == 2:
            if not stack:
                raise ValueError('Unbalanced appended tree')
            if stack == ['', 'chosen']:
                if chosen_end is not None:
                    raise ValueError('Duplicate chosen node')
                chosen_end = tag
            stack.pop()
        elif token == 3:
            if not stack or offset + 8 > end:
                raise ValueError('Invalid appended-tree property')
            length, index = struct.unpack_from('>II', data, offset)
            offset += 8
            if offset + length > end or index >= len(strings):
                raise ValueError('Invalid appended-tree property bounds')
            name = strings[index:strings.index(0, index)].decode()
            value = data[offset:offset + length]
            offset = (offset + length + 3) & ~3
            if stack == ['', 'chosen'] and name == 'bootargs':
                if argument is not None or not value.endswith(b'\0') or b'\0' in value[:-1]:
                    raise ValueError('Invalid or duplicate chosen bootargs')
                argument = (tag, offset, value[:-1].decode('ascii'))
        elif token == 9:
            if stack:
                raise ValueError('Unbalanced appended tree')
            ended = True
            break
        elif token != 4:
            raise ValueError('Invalid appended-tree token')
    if not ended or chosen_end is None:
        raise ValueError('Appended tree requires a chosen node')
    return argument or (chosen_end, chosen_end, '')


def snapshot_arguments(command, kernel_test, restart_probe, command_line):
    if command_line is not None:
        checked_command_line(command_line)
        command = command_line
    flags = [word for word in command.split() if word.startswith('k2_slot_log=')]
    if flags and flags != ['k2_slot_log=1']:
        raise ValueError('Conflicting snapshot boot flag')
    additions = [] if flags else ['k2_slot_log=1']
    trial_flags = [word for word in command.split() if word.startswith('k2_kernel_test=')]
    if kernel_test:
        if trial_flags and trial_flags != ['k2_kernel_test=1']:
            raise ValueError('Conflicting kernel-test boot flag')
        if not trial_flags:
            additions.append('k2_kernel_test=1')
    probe_flags = [word for word in command.split() if word.startswith('k2_restart_probe=')]
    desired_probe = restart_flag(restart_probe).strip()
    if restart_probe:
        if not kernel_test or (probe_flags and probe_flags != [desired_probe]):
            raise ValueError('Restart probe requires an unambiguous kernel-test flag')
        if not probe_flags:
            additions.append(desired_probe)
    elif probe_flags:
        raise ValueError('Unexpected restart probe flag')
    return command, additions


def replace_bootargs(data, header, start, end, strings_start, strings_end, strings, left, right, value):
    index = strings.find(b'bootargs\0')
    if index < 0:
        index = len(strings)
        strings += b'bootargs\0'
    prop = struct.pack('>III', 3, len(value), index) + value + bytes(-len(value) % 4)
    structure = data[start:left] + prop + data[right:end]
    result = bytearray(data[:start] + structure + data[end:strings_start] +
                       strings + data[strings_end:])
    header[1] = len(result)
    header[3] = start + len(structure) + strings_start - end
    header[8], header[9] = len(strings), len(structure)
    struct.pack_into('>10I', result, 0, *header)
    return bytes(result)


def appended_slot_log_tree(data, kernel_test=False, restart_probe=False, *, command_line=None):
    """Set the explicit snapshot flag in /chosen without rewriting other nodes."""
    header, start, end, strings_start, strings_end, strings = appended_tree_layout(data)
    left, right, command = find_chosen_bootargs(data, start, end, strings)
    command, additions = snapshot_arguments(command, kernel_test, restart_probe, command_line)
    if not additions and command_line is None:
        return data
    value = ' '.join(command.split() + additions).encode() + b'\0'
    return replace_bootargs(data, header, start, end, strings_start, strings_end, strings,
                            left, right, value)


def boot_image(kernel, dtb, model, slot_log=False, kernel_test=False, restart_probe=False, *, command_line=None):
    if restart_probe and (not kernel_test or not slot_log or model != 'k2-plus'):
        raise ValueError('Emergency restart probe requires the guarded Plus kernel test')
    command_line = checked_command_line(CMDLINE if command_line is None else command_line)
    command_line += (' k2_slot_log=1' if slot_log else '') + (' k2_kernel_test=1' if kernel_test else '') + restart_flag(restart_probe)
    return android.android_boot_image(kernel, dtb, 'k2diag-' + model.removeprefix('k2-'), command_line)


DiagnosticKernel = namedtuple('DiagnosticKernel', 'config pwm_stage kernel dtb peripheral '
                              'stock_wait watchdog_first combined')


def load_wireless_inputs(args, km, um):
    wireless = None
    query = None
    bundle = getattr(args, 'wireless_bundle', None)
    if bundle is not None:
        if args.device_tree != 'appended' or not args.slot_log:
            raise ValueError('Wireless diagnostics require the guarded appended-tree path')
        wireless = wireless_tools().load(bundle, args.model)
        if um.get('wireless_bundle_sha256') != wireless['manifest_sha256']:
            raise ValueError('Userspace was built with a different wireless bundle')
        if um.get('wireless_tool_sha256') != sha((ROOT / 'compatibility-check/developer/wireless-diagnostic.py').read_bytes()):
            raise ValueError('Rebuild private userspace: wireless preparation changed')
        if km.get('contains_printer_identity') is not True:
            raise ValueError('Wireless diagnostics require private kernel artifacts')
        os.umask(0o077)
    if bool(um.get('contains_printer_identity')) != (wireless is not None):
        raise ValueError('Private wireless userspace requires its explicit bundle')
    query_folder = getattr(args, 'wireless_query', None)
    if query_folder is not None:
        if wireless is None:
            raise ValueError('Capability queries require private wireless inputs')
        query = query_tools().load(query_folder)
    if um.get('wireless_query_manifest_sha256') != (query['manifest_sha256'] if query else None):
        raise ValueError('Userspace query tool differs from the explicit query artifact')
    if query is not None and um.get('wireless_regulatory_sha256') != sha((ROOT / 'compatibility-check/runtime/diagnostic/wireless-regulatory').read_bytes()):
        raise ValueError('Rebuild userspace: regulatory reporter changed')
    return wireless, query


def verify_kernel_inputs(args, km):
    if km.get('model') != args.model or km.get('profile') != 'diagnostic':
        raise ValueError('Expected a diagnostic kernel for the selected model')
    config = checked_file(args.kernel, km, 'kernel.config')
    pwm_stage = check_config(config)
    if km.get('diagnostic_pwm_stage', 'disabled') != ('controller-only' if pwm_stage else 'disabled'):
        raise ValueError('PWM stage manifest does not match the compiled configuration')
    kernel = checked_file(args.kernel, km, 'zImage')
    dtb = checked_file(args.kernel, km, args.model + '.dtb')
    peripheral = b'CONFIG_K2_PERIPHERAL_DIAGNOSTICS=y' in config.splitlines()
    stock_wait = b'CONFIG_K2_STOCK_WATCHDOG_WAIT=y' in config.splitlines()
    watchdog_first = b'CONFIG_K2_WATCHDOG_FIRST=y' in config.splitlines()
    if km.get('watchdog_first_restart_probe',False) != watchdog_first or (watchdog_first and (args.model!='k2-plus' or not peripheral or stock_wait)):
        raise ValueError('Watchdog-first priority requires the explicitly selected Plus peripheral probe')
    if km.get('stock_watchdog_wait_probe', False) != stock_wait or (stock_wait and (args.model != 'k2-plus' or not peripheral)):
        raise ValueError('Stock watchdog wait requires the explicitly selected Plus peripheral probe')
    check_tree(dtb, args.model, pwm_backlight_only=pwm_stage, peripheral_drivers=peripheral)
    combined = checked_file(args.kernel, km, 'zImage-dtb')
    if combined != kernel + dtb or dtb[:4] != b'\xd0\x0d\xfe\xed':
        raise ValueError('Kernel/device-tree composition mismatch')
    if embedded_config(kernel) != config:
        raise ValueError('Embedded kernel configuration differs from the exported configuration')
    return DiagnosticKernel(config, pwm_stage, kernel, dtb, peripheral, stock_wait, watchdog_first, combined)


def verify_userspace_binaries(args, km, um, config):
    busybox = checked_file(args.userspace, um, 'busybox')
    busybox_config = checked_file(args.userspace, um, 'busybox.config').decode()
    if 'CONFIG_STATIC=y' not in busybox_config.splitlines():
        raise ValueError('Diagnostic BusyBox configuration must be static')
    check_static_arm(busybox)
    if set(um.get('applets', [])) != set(APPLETS):
        raise ValueError('Unexpected diagnostic applets')
    logger = checked_file(args.userspace, um, 'k2-persist')
    check_static_arm(logger)
    slot_logger = checked_file(args.userspace, um, 'k2-slotlog')
    check_slot_logger(slot_logger)
    for field, name in [('logger_source_sha256', 'persist.c'), ('slot_logger_source_sha256', 'slotlog.c')]:
        if um.get(field) != sha((ROOT / 'compatibility-check/runtime/diagnostic' / name).read_bytes()):
            raise ValueError('Rebuild userspace: logger sources changed')
    peripheral_marker = b'CONFIG_K2_PERIPHERAL_DIAGNOSTICS=y' in config.splitlines()
    if km.get('diagnostic_peripherals', False) != peripheral_marker or um.get('diagnostic_peripherals', False) != peripheral_marker:
        raise ValueError('Kernel/userspace peripheral stages do not match')
    peripheral_binary = None
    if peripheral_marker:
        if um.get('peripheral_source_sha256') != sha((ROOT / 'compatibility-check/runtime/diagnostic/peripherals.c').read_bytes()):
            raise ValueError('Rebuild userspace: peripheral reporter source changed')
        peripheral_binary = checked_file(args.userspace, um, 'k2-peripherals')
    return busybox, logger, slot_logger, peripheral_marker, peripheral_binary


def load_optional_runtime(args, um, peripheral_marker, stock_wait, watchdog_first):
    operator = None
    if getattr(args, 'operator_runtime', None):
        if not peripheral_marker or not getattr(args, 'kernel_test', False):
            raise ValueError('Operator checks require peripheral and kernel-test modes')
        operator = operator_tools().load(args.operator_runtime)
        operator['input_binary'] = checked_file(args.userspace, um, 'k2-network-input')
    if um.get('operator_runtime_sha256') != (operator['manifest_sha256'] if operator else None):
        raise ValueError('Operator runtime differs from userspace or requires its explicit bundle')
    watchdog = None
    expiry_probe = getattr(args, 'watchdog_expiry_probe', False)
    if expiry_probe:
        if operator is not None or not peripheral_marker or not getattr(args,'kernel_test',False) or stock_wait or watchdog_first:
            raise ValueError('Expiry probe requires the no-USB Plus peripheral test without the wait-loop experiment')
        if um.get('watchdog_expiry_source_sha256') != sha((ROOT/'compatibility-check/runtime/diagnostic/watchdog-expiry.c').read_bytes()):
            raise ValueError('Rebuild the explicitly selected watchdog expiry helper')
        watchdog = checked_file(args.userspace, um, 'k2-watchdog-expiry')
    if bool(um.get('watchdog_expiry_source_sha256')) != expiry_probe:
        raise ValueError('Watchdog expiry userspace requires its explicit image option')
    return operator, watchdog, expiry_probe


def verify_embedded_ramdisk(args, km, um, kernel, dtb, combined, archive):
    if archive != checked_file(args.userspace, um, 'initramfs.cpio'):
        raise ValueError('Userspace initramfs differs from the current diagnostic scripts')
    if km.get('initramfs_sha256') != sha(archive):
        raise ValueError('Kernel was built with a different initramfs')
    found = False
    for match in re.finditer(b'\x1f\x8b\x08', kernel):
        try:
            if archive in zlib.decompress(kernel[match.start():], 16 + zlib.MAX_WBITS):
                found = True
                break
        except zlib.error:
            continue
    if not found:
        raise ValueError('Diagnostic initramfs not found inside the compressed kernel')
    if append_linux_tree(kernel, dtb) != combined:
        raise ValueError('Appended diagnostic tree differs from the kernel artifact')


def select_trial_options(args, expiry_probe, watchdog_first, operator, config):
    slot_log = args.slot_log
    kernel_test = getattr(args, 'kernel_test', False)
    restart_probe = getattr(args, 'emergency_restart_probe', False)
    if expiry_probe:
        if restart_probe:
            raise ValueError('Select only one restart experiment')
        restart_probe = 'watchdog-expiry'
    if watchdog_first and (not kernel_test or restart_probe or operator is not None):
        raise ValueError('Watchdog-first priority requires normal no-USB kernel-test restart')
    if kernel_test and (not slot_log or args.device_tree != 'appended' or args.model != 'k2-plus'):
        raise ValueError('Kernel-test mode requires Plus, appended tree and slot logging')
    if restart_probe is True and (not kernel_test or operator is not None or
                          b'CONFIG_MAGIC_SYSRQ=y' not in config.splitlines() or
                          b'CONFIG_MAGIC_SYSRQ_DEFAULT_ENABLE=0x0' not in config.splitlines()):
        raise ValueError('Emergency restart probe requires a no-USB kernel test with keyboard SysRq disabled')
    return slot_log, kernel_test, restart_probe


def assemble_diagnostic_image(args, kernel, dtb, combined, pwm_stage, peripheral, wireless, trial):
    slot_log, kernel_test, restart_probe = trial
    if wireless is not None:
        dtb = wireless_tools().preserve_mac(dtb, wireless['mac'])
        check_tree(dtb, args.model, pwm_backlight_only=pwm_stage, peripheral_drivers=peripheral)
        combined = append_linux_tree(kernel, dtb)
    if slot_log and args.device_tree == 'appended':
        dtb = appended_slot_log_tree(dtb, kernel_test, restart_probe)
        check_tree(dtb, args.model, pwm_backlight_only=pwm_stage, peripheral_drivers=peripheral)
        combined = append_linux_tree(kernel, dtb)
    # Clear the appended-DTB probe word; otherwise stale RAM could look like a tree.
    linux_payload = combined if args.device_tree == 'appended' else kernel + bytes(4)
    bootloader_dtb = pad_bootloader_tree(dtb)
    check_tree(bootloader_dtb, args.model, pwm_backlight_only=pwm_stage, peripheral_drivers=peripheral)
    image = boot_image(linux_payload, bootloader_dtb, args.model, slot_log, kernel_test, restart_probe)
    if slot_log:
        spec = importlib.util.spec_from_file_location('slotlog', ROOT / 'compatibility-check/developer/slot-log.py')
        slotlog = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(slotlog)
        image = slotlog.arm(image, journal=kernel_test)
    return image, combined, dtb, bootloader_dtb


def publish_diagnostic(args, kernel_inputs, ramdisk_data, image_data, wireless, query, operator, expiry_probe, trial):
    config, kernel = kernel_inputs.config, kernel_inputs.kernel
    peripheral, stock_wait = kernel_inputs.peripheral, kernel_inputs.stock_wait
    watchdog_first = kernel_inputs.watchdog_first
    archive, compressed = ramdisk_data
    image, combined, dtb, bootloader_dtb = image_data
    slot_log, kernel_test, restart_probe = trial
    args.output.mkdir(parents=True, exist_ok=True)
    if wireless is not None:
        args.output.chmod(0o700)
    files = {'initramfs.cpio': archive, 'initramfs.cpio.gz': compressed,
             'boot.img': image, 'zImage': kernel, 'zImage-dtb': combined, 'kernel.config': config,
             args.model + '.dtb': dtb, 'bootloader.dtb': bootloader_dtb}
    for name, data in files.items():
        (args.output / name).write_bytes(data)
    manifest = {'schema': 1, 'model': args.model, 'status': 'offline-only-not-hardware-qualified',
                'format': 'android-boot-v2', 'slot_size': LIMIT,
                'initramfs': 'built-in', 'diagnostic_peripherals': peripheral, 'linux_device_tree': args.device_tree + '-diagnostic-tree',
                'contains_printer_identity': wireless is not None,
                'wireless_bundle_sha256': wireless['manifest_sha256'] if wireless else None,
                'wireless_tool_sha256': sha((ROOT / 'compatibility-check/developer/wireless-diagnostic.py').read_bytes()) if wireless else None,
                'wireless_query_manifest_sha256': query['manifest_sha256'] if query else None,
                'bootloader_fdt_padding': FDT_FIXUP_PADDING,
                'bootloader_fdt_address': hex(BOOTLOADER_FDT_ADDRESS),
                'slot_log': ('marked-bootB-tail-two-phase' if kernel_test else 'marked-bootB-tail-one-shot') if slot_log else None,
                'kernel_test': kernel_test,
                'slot_log_flag_source': ('appended-chosen-and-header' if args.device_tree == 'appended' else 'header') if slot_log else None,
                'operator_runtime_sha256': operator['manifest_sha256'] if operator else None,
                'report_transport': 'stock-ssh-after-rollback' if kernel_test else 'USB0-generic-serial; stock-ssh-after-rollback; optional-wired-http-8080',
                'logs': 'UDISK/k2-unlocked-diagnostics/boot-NN; RAM fallback',
                'command_line': CMDLINE + (' k2_slot_log=1' if slot_log else '') + (' k2_kernel_test=1' if kernel_test else '') + restart_flag(restart_probe),
                'restart_method': 'watchdog-expiry-probe' if expiry_probe else 'sysrq-emergency-probe' if restart_probe else 'normal',
                'watchdog_wait': 'stock-single-program-probe' if stock_wait else 'mainline',
                'watchdog_restart_priority':255 if watchdog_first else 128,
                'files': {name: sha(data) for name, data in files.items()},
                'kernel_manifest_sha256': sha((args.kernel / 'manifest.json').read_bytes()),
                'userspace_manifest_sha256': sha((args.userspace / 'manifest.json').read_bytes()),
                'logger_source_sha256': sha((ROOT / 'compatibility-check/runtime/diagnostic/persist.c').read_bytes()),
                'slot_logger_source_sha256': sha((ROOT / 'compatibility-check/runtime/diagnostic/slotlog.c').read_bytes()),
                'init_sha256': sha((ROOT / 'compatibility-check/runtime/diagnostic/init').read_bytes()),
                'wireless_regulatory_sha256': sha((ROOT / 'compatibility-check/runtime/diagnostic/wireless-regulatory').read_bytes()) if query else None,
                'dhcp_sha256': sha((ROOT / 'compatibility-check/runtime/diagnostic/dhcp').read_bytes()),
                'usb_sha256': sha((ROOT / 'compatibility-check/runtime/diagnostic/usb').read_bytes())}
    (args.output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')


def prepare(args):
    if args.model not in ('k2-plus', 'k2-pro'):
        raise ValueError('Unknown diagnostic model')
    if args.output.exists() and any(args.output.iterdir()):
        raise ValueError('Use a fresh output directory')
    km = json.loads((args.kernel / 'manifest.json').read_text())
    um = json.loads((args.userspace / 'manifest.json').read_text())
    wireless, query = load_wireless_inputs(args, km, um)
    kernel_inputs = verify_kernel_inputs(args, km)
    config, pwm_stage, kernel, dtb, peripheral, stock_wait, watchdog_first, combined = kernel_inputs
    busybox, logger, slot_logger, peripheral_marker, peripheral_binary = verify_userspace_binaries(
        args, km, um, config)
    operator, watchdog, expiry_probe = load_optional_runtime(
        args, um, peripheral_marker, stock_wait, watchdog_first)
    archive, compressed = ramdisk(busybox, logger, slot_logger, wireless, query, peripheral_binary, operator, watchdog)
    verify_embedded_ramdisk(args, km, um, kernel, dtb, combined, archive)
    trial = select_trial_options(args, expiry_probe, watchdog_first, operator, config)
    image_data = assemble_diagnostic_image(args, kernel, dtb, combined, pwm_stage, peripheral, wireless, trial)
    publish_diagnostic(args, kernel_inputs, (archive, compressed), image_data, wireless, query,
                       operator, expiry_probe, trial)
    print('Prepared local diagnostic image; nothing uploaded or installed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', choices=('k2-plus', 'k2-pro'), required=True)
    parser.add_argument('--kernel', type=Path, required=True)
    parser.add_argument('--userspace', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--device-tree', choices=('appended', 'bootloader'), default='appended',
                        help='Select the Linux tree source; both use the same restricted diagnostic tree')
    parser.add_argument('--kernel-test', action='store_true',
                        help='Two saved checkpoints, no USB/userdata logging, 90-second automatic reboot attempt')
    parser.add_argument('--emergency-restart-probe', action='store_true',
                        help='Development-only no-USB comparison using guarded SysRq emergency restart')
    parser.add_argument('--watchdog-expiry-probe', action='store_true',
                        help='Development-only direct watchdog expiry without shutting down Linux')
    parser.add_argument('--slot-log', action='store_true',
                        help='Arm the guarded one-shot B-tail log window and preserve its explicit boot flag')
    parser.add_argument('--operator-runtime', type=Path, help='Development-only USB-fed Wi-Fi and physical touch checks')
    parser.add_argument('--wireless-bundle', type=Path,
                        help='Private same-printer K2 Plus firmware initialization inputs; never redistribute')
    parser.add_argument('--wireless-query', type=Path,
                        help='Pinned static iw artifacts for read-only capability reporting')
    args = parser.parse_args()
    try:
        prepare(args)
    except (ValueError, OSError, KeyError, zlib.error, struct.error) as error:
        parser.exit(1, f'Preparation failed: {error}\n')
