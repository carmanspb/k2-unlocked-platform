# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Validate bounded Wi-Fi packaging and isolated trial outcomes."""
import hashlib
import io
import json
from pathlib import Path
import runpy
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RELEASE = '6.18.66-k2unlocked-0.1.0'
MODULES = {
    'kernel/brcmfmac.ko': ['kernel/cfg80211.ko', 'kernel/brcmutil.ko'],
    'kernel/brcmfmac-wcc.ko': ['kernel/brcmfmac.ko', 'kernel/cfg80211.ko', 'kernel/brcmutil.ko'],
    'kernel/cfg80211.ko': [],
    'kernel/brcmutil.ko': [],
    'extra/aic8800_bsp.ko': [],
    'extra/aic8800_fdrv.ko': ['extra/aic8800_bsp.ko', 'kernel/cfg80211.ko'],
    'kernel/unrelated.ko': [],
}


def module_fixture(kernel, release=RELEASE, modules=None):
    modules = MODULES if modules is None else modules
    archive = kernel / 'modules.tar'
    def add(bundle, path, data):
        name = f'lib/modules/{release}/{path}'
        member = tarfile.TarInfo(name)
        member.size = len(data)
        bundle.addfile(member, io.BytesIO(data))
    with tarfile.open(archive, 'w') as bundle:
        for path in modules:
            add(bundle, path, path.encode())
        dependencies = ''.join(path + ': ' + ' '.join(deps) + '\n' for path, deps in modules.items())
        add(bundle, 'modules.dep', dependencies.encode())
    return hashlib.sha256(archive.read_bytes()).hexdigest()


class WiFiPackage(unittest.TestCase):
    def test_exact_closure_and_manifest_mismatch(self):
        install = runpy.run_path(str(ROOT / 'build/wifi-modules.py'))['install']
        with tempfile.TemporaryDirectory() as temporary:
            kernel = Path(temporary)
            digest = module_fixture(kernel)
            (kernel / 'manifest.json').write_text(json.dumps({'files': {'modules.tar': digest}}))
            destination = kernel / 'tree'
            destination.mkdir()
            result = install(destination, kernel, RELEASE)
            self.assertEqual(set(result), set(MODULES) - {'kernel/unrelated.ko'})
            self.assertEqual(set(p.relative_to(destination / f'lib/modules/{RELEASE}').as_posix()
                                 for p in destination.rglob('*.ko')), set(result))
            self.assertNotIn('unrelated', (destination / f'lib/modules/{RELEASE}/modules.dep').read_text())
            (kernel / 'modules.tar').write_bytes(b'wrong')
            with self.assertRaisesRegex(ValueError, 'manifest'):
                install(destination, kernel, RELEASE)

    def test_missing_dependency_is_rejected(self):
        install = runpy.run_path(str(ROOT / 'build/wifi-modules.py'))['install']
        with tempfile.TemporaryDirectory() as temporary:
            kernel = Path(temporary)
            digest = module_fixture(kernel, modules={p: d for p, d in MODULES.items()
                                                       if p != 'kernel/cfg80211.ko'})
            (kernel / 'manifest.json').write_text(json.dumps({'files': {'modules.tar': digest}}))
            with self.assertRaisesRegex(ValueError, 'Missing Wi-Fi module dependency'):
                install(kernel / 'tree', kernel, RELEASE)


class WiFiRuntime(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sys = self.root / 'sys'
        self.sdio = self.sys / 'bus/sdio/devices'
        self.sdio.mkdir(parents=True)
        self.parameter = self.sys / 'module/firmware_class/parameters/path'
        self.parameter.parent.mkdir(parents=True)
        self.parameter.write_text('original\n')
        self.calls = self.root / 'calls'
        self.calls.write_text('')
        self.firmware = self.root / 'firmware'
        self.modprobe = self.root / 'modprobe'
        self.ifconfig = self.root / 'ifconfig'
        self.stub(self.firmware, f'echo "$*" >> "{self.calls}"\nexit 0')
        self.stub(self.modprobe, f'echo "$*" >> "{self.calls}"\nexit 0')
        self.stub(self.ifconfig, f'echo "$*" >> "{self.calls}"\nexit 0')
        original = (ROOT / 'runtime/shared-trial/wifi-check').read_text()
        # Redirect real script's absolute sysfs and executable paths into a
        # test-only tree. The deployed script accepts no such overrides.
        self.script = original.replace('/sys/', str(self.sys) + '/').replace(
            '/bin/k2-wifi-firmware', str(self.firmware)).replace(
            '/run/wifi-module.log', str(self.root / 'module.log')).replace(
            'modprobe "$module"', f'{self.modprobe} "$module"').replace(
            'ifconfig wlan0 down', f'{self.ifconfig} wlan0 down').replace('sleep 1', ':')
        self.wlan = self.sys / 'class/net/wlan0'

    def stub(self, path, contents):
        path.write_text('#!/bin/sh\n' + contents + '\n')
        path.chmod(0o755)

    def radio(self, alias, function, *, driver=None, wlan=False):
        name = self.sdio / f'mmc1:0001:{function}'
        name.mkdir()
        (name / 'modalias').write_text(alias + '\n')
        if driver:
            target = self.sys / 'bus/sdio/drivers' / driver
            target.mkdir(parents=True, exist_ok=True)
            (name / 'driver').symlink_to(target)
        if wlan:
            self.wlan.mkdir(parents=True)
            (self.wlan / 'device').symlink_to(name)
            (self.wlan / 'flags').write_text('0x1002\n')
        return name

    def check(self, status, calls=''):
        result = subprocess.run(['/bin/sh', '-c', self.script], text=True, capture_output=True, check=True, timeout=5)
        self.assertIn('wifi-check=' + status + '\n', result.stdout)
        self.assertEqual(self.calls.read_text(), calls)
        self.assertEqual(self.parameter.read_text(), 'original\n')

    def test_no_radio_or_unknown_radio_never_loads_any_module(self):
        self.check('no-radio')
        self.radio('sdio:c07v1234d5678', 1)
        self.check('unsupported')

    def test_broadcom_ap6256(self):
        self.radio('sdio:c00v02D0dA9BF', 1, driver='brcmfmac', wlan=True)
        self.radio('sdio:c02v02D0dA9BF', 2, driver='brcmfmac')
        self.check('registered-down', 'ap6256\nbrcmfmac\n')

    def test_broadcom_ap6212a(self):
        self.radio('sdio:c00v02D0dA9A6', 1, driver='brcmfmac', wlan=True)
        self.radio('sdio:c02v02D0dA9A6', 2, driver='brcmfmac')
        self.check('registered-down', 'ap6212a\nbrcmfmac\n')

    def test_aic_dc_both_functions(self):
        self.radio('sdio:c07vC8A1dC08D', 1, driver='aicwf_sdio', wlan=True)
        self.radio('sdio:c07vC8A1dC18D', 2, driver='aicbsp_sdio')
        self.check('registered-down', 'aic8800dc\naic8800_fdrv\n')

    def test_aic_d80_both_functions(self):
        self.radio('sdio:c07vC8A1d0082', 1, driver='aicwf_sdio', wlan=True)
        self.radio('sdio:c07vC8A1d0182', 2, driver='aicbsp_sdio')
        self.check('registered-down', 'aic8800d80\naic8800_fdrv\n')

    def test_aic_emulated_shared_identity_pair(self):
        self.radio('sdio:c07vC8A1dC08D', 1, driver='aicwf_sdio', wlan=True)
        self.radio('sdio:c07vC8A1dC08D', 2, driver='aicbsp_sdio')
        self.check('registered-down', 'aic8800dc\naic8800_fdrv\n')

    def test_missing_secondary_never_loads_driver(self):
        self.radio('sdio:c07vC8A1dC08D', 1)
        self.check('secondary-missing')

    def test_unexpected_interface_up_is_reported_and_closed(self):
        self.radio('sdio:c00v02D0dA9BF', 1, driver='brcmfmac', wlan=True)
        self.radio('sdio:c02v02D0dA9BF', 2, driver='brcmfmac')
        (self.wlan / 'flags').write_text('0x1003\n')
        self.check('interface-unexpected-up', 'ap6256\nbrcmfmac\nwlan0 down\n')

    def test_firmware_unavailable_does_not_load_module(self):
        self.radio('sdio:c00v02D0dA9BF', 1)
        self.radio('sdio:c02v02D0dA9BF', 2)
        self.stub(self.firmware, 'exit 1')
        self.check('firmware-unavailable')

    def test_module_load_failure_restores_firmware_path(self):
        self.radio('sdio:c00v02D0dA9BF', 1)
        self.radio('sdio:c02v02D0dA9BF', 2)
        self.stub(self.modprobe, 'exit 1')
        self.check('module-load-failed', 'ap6256\n')

    def test_no_binding_is_not_passed(self):
        self.radio('sdio:c00v02D0dA9BF', 1)
        self.radio('sdio:c02v02D0dA9BF', 2)
        self.check('bind-or-registration-failed', 'ap6256\nbrcmfmac\n')

    def test_expected_secondary_driver_not_bound(self):
        self.radio('sdio:c07vC8A1dC08D', 1, driver='aicwf_sdio', wlan=True)
        self.radio('sdio:c07vC8A1dC18D', 2)
        self.check('bind-or-registration-failed', 'aic8800dc\naic8800_fdrv\n')

    def test_wifi_failure_or_timeout_cannot_stop_startup(self):
        source = (ROOT / 'runtime/shared-trial/init').read_text()
        block = source[source.index('wifi_parameter=/sys/module/firmware_class/parameters/path'):
                       source.index('checkpoint wifi-done')]
        path = self.root / 'wifi-check'
        # Execute the real orchestration with a short test deadline.
        block = block.replace('/bin/k2-wifi-firmware probe', 'setsid ' + str(path)).replace(
            'run_bounded 4 /bin/k2-wifi-firmware cleanup', ':').replace(
            'persist_snapshot shared-device-tree', ':').replace(
            '/sys/module/firmware_class/parameters/path', str(self.parameter)).replace(
            '/run/wifi-check.log', str(self.root / 'probe.log')).replace(
            'sleep 1', 'sleep 0.01')
        log = self.root / 'trial.log'
        for command, expected in [('echo wifi-check=module-load-failed', 'module-load-failed'),
                                  ('exit 1', 'probe-error'),
                                  ('sleep 60', 'probe-timeout')]:
            with self.subTest(command=command):
                self.stub(path, command)
                log.write_text('')
                result = subprocess.run(['/bin/sh', '-efu', '-c',
                    f'log="{log}"\n{block}\nprintf "continued\\n" >>"$log"\n'],
                    text=True, capture_output=True, check=True, timeout=6)
                self.assertIn('wifi-check=' + expected, log.read_text(), result.stderr)
                self.assertIn('continued', log.read_text())
