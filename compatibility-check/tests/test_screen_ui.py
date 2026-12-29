# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Check landscape rotation and framebuffer guards without display hardware."""
import ctypes
import hashlib
import importlib.util
import json
from pathlib import Path
import runpy
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from test_wifi_trial import module_fixture

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which('cc'), 'native compiler required')
class ScreenUI(unittest.TestCase):
    def test_splash_messages_have_glyphs_and_fit_the_display(self):
        renderer = ROOT / 'compatibility-check/runtime/diagnostic'
        font = (renderer / 'screen-font.h').read_text()
        advances = {chr(int(code)): int(width) for code, width in re.findall(r'^ \{(\d+),(\d+),\{', font, re.M)}
        self.assertEqual(set(advances), {chr(code) for code in range(32, 127)})
        for message in re.findall(r'"([^"]+)"', (renderer / 'screen-ui.h').read_text()):
            if message.endswith('.h'):
                continue
            with self.subTest(message=message):
                self.assertLess(sum(advances[char] for char in message), 780)

    def test_evidence_failure_uses_fixed_reason_codes(self):
        init = (ROOT / 'compatibility-check/runtime/shared-trial/init').read_text()
        function = init[init.index('evidence_failure_reason()'):init.index('persist_snapshot()')]
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'logger.stderr'
            for status, message, expected in (
                (1, 'UDISK needs stock filesystem recovery: Structure needs cleaning', 'unknown'),
                (1, 'logging UDISK mount: Input/output error', 'writable'),
                (1, 'protect non-log partition: Device or resource busy', 'protection'),
                (124, '', 'timeout'),
                (1, 'unexpected private detail', 'unknown'),
            ):
                with self.subTest(status=status, expected=expected):
                    log.write_text(message + '\n')
                    reason = subprocess.check_output(
                        ['sh', '-c', function + 'evidence_failure_reason "$@"', 'sh', str(status), str(log)],
                        text=True,
                    )
                    self.assertEqual(reason.strip(), expected)

    def write_rotation_harness(self, source):
        source.write_text('''#include <linux/fb.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>
#define K2_SPLASH_ONLY
#include "''' + str(ROOT / 'compatibility-check/runtime/diagnostic/screen-ui.h') + '''"
int check(int cw) {
 unsigned nx=0,ny=0;
 for(int y=0;y<480;y++)for(int x=0;x<800;x++) {
  if(ui_map(x,y,cw,&nx,&ny))return 1;
  if(nx>=480 || ny>=800)return 2;
  if((cw?(int)ny:799-(int)ny)!=x || (cw?479-(int)nx:(int)nx)!=y)return 3;
 }
 if(!ui_map(-1,0,cw,&nx,&ny) || !ui_map(800,0,cw,&nx,&ny) ||
    !ui_map(0,480,cw,&nx,&ny))return 4;
 struct fb_var_screeninfo v={.red={.offset=16},.green={.offset=8},.blue={.offset=0}};
 struct fb_fix_screeninfo f={.line_length=480*4+16};
 size_t span=(size_t)f.line_length*800;
 unsigned char *all=malloc(span+128),*rgb=malloc(K2_SPLASH_BYTES);
 if(!all || !rgb)return 5;
 memset(all,0xa5,span+128);memset(rgb,80,K2_SPLASH_BYTES);
 ui_splash(all+64,&v,&f,rgb,cw,"wifi",NULL);
 ui_map(20,20,cw,&nx,&ny);uint32_t pixel;
 memcpy(&pixel,all+64+ny*f.line_length+nx*4,4);
 if(pixel!=0x505050)return 6;
 unsigned heading_pixels=0;
 for(int y=338;y<374;y++)for(int x=0;x<800;x++) {
  ui_map(x,y,cw,&nx,&ny);
  memcpy(&pixel,all+64+ny*f.line_length+nx*4,4);
  if(pixel!=0x505050)heading_pixels++;
 }
 if(!heading_pixels)return 10;
 ui_map(400,386,cw,&nx,&ny);
 memcpy(&pixel,all+64+ny*f.line_length+nx*4,4);
 if(pixel!=0x505050)return 11;
 ui_target(all+64,&v,&f,cw,60,60,1);
 ui_map(60,60,cw,&nx,&ny);
 memcpy(&pixel,all+64+ny*f.line_length+nx*4,4);
 if(pixel!=0xffdc00)return 7;
 for(unsigned i=0;i<64;i++)if(all[i]!=0xa5 || all[span+64+i]!=0xa5)return 8;
 for(unsigned y=0;y<800;y++)for(unsigned x=1920;x<f.line_length;x++)
  if(all[64+y*f.line_length+x]!=0xa5)return 9;
 free(all);free(rgb);return 0;
}
''')

    def test_rotation_rendering_and_guard_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source = folder / 'screen.c'
            self.write_rotation_harness(source)
            library = folder / 'screen.so'
            subprocess.run(['cc', '-shared', '-fPIC', '-O2', '-Wall', '-Wextra', '-Werror',
                            str(source), '-o', str(library)], check=True)
            check = ctypes.CDLL(str(library)).check
            for clockwise in (0, 1):
                self.assertEqual(check(clockwise), 0)

    def test_bundled_asset_is_fixed_rgb_without_metadata(self):
        spec = importlib.util.spec_from_file_location('screen_assets', ROOT / 'compatibility-check/support/screen-assets.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(len(module.pixels()), 800 * 480 * 3)

    @unittest.skipUnless(all(shutil.which(tool) for tool in
                             ('arm-linux-gnueabihf-gcc', 'mksquashfs', 'unsquashfs')),
                         'ARM cross-compiler and SquashFS tools required')
    def check_packaged_screen(self, packed_root, manifest, support):
        def read_image(path):
            return subprocess.check_output(['unsquashfs', '-cat', str(packed_root), path])

        artwork = read_image('usr/share/k2-unlocked/kernel-test/splash.rgb')
        self.assertEqual(artwork, runpy.run_path(str(support / 'screen-assets.py'))['pixels']())
        renderer = read_image('bin/k2-splash')
        self.assertTrue(read_image('bin/k2-root-evidence'))
        runpy.run_path(str(support / 'prepare-diagnostic.py'))['check_static_arm'](read_image('bin/k2-usb-irq-evidence'))
        runpy.run_path(str(support / 'prepare-diagnostic.py'))['check_static_arm'](renderer)
        for name, data in (('renderer', renderer), ('artwork', artwork)):
            self.assertEqual(manifest['splash'][name + '_sha256'], hashlib.sha256(data).hexdigest())
        self.assertTrue(read_image('usr/share/licenses/k2-kernel-test/Noto-LICENSE'))
        init = read_image('sbin/init').decode()
        self.assertIn('/bin/k2-splash --splash', init)
        stages = ['kernelcheck', 'display', 'wifi', 'touchdetect', 'udiskcheck', 'camera', 'gathering', 'saving', 'returning']
        positions = [init.index('screen_stage ' + stage + '\n') for stage in stages]
        self.assertEqual(positions, sorted(positions))
        self.assertLess(init.index('durable_checkpoint ram-workspace'), init.index('/proc/cmdline'))
        self.assertLess(init.index('durable_checkpoint device-tree'), init.index('screen_stage display'))
        self.assertLess(init.index('Compatibility noninteractive checks completed.'), init.index('durable_checkpoint touch-start'))
        self.assertLess(init.index('durable_checkpoint touch-start'), init.index('/bin/k2-splash --touch-targets'))
        for stage in ('logcontinue', 'logreturn', 'logstopped', 'trialstopped'):
            self.assertIn('screen_stage ' + stage, init)

    def test_shared_release_contains_the_stage_display(self):
        build = ROOT / 'compatibility-check/build'
        support = ROOT / 'compatibility-check/support'
        rootfs_builder = runpy.run_path(str(build / 'build-shared-trial-rootfs.py'))
        packager = runpy.run_path(str(build / 'release-package.py'))
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            kernel = work / 'kernel'
            kernel.mkdir()
            version = '6.18.66-k2unlocked-0.1.0'
            filename = version + '.img'
            boot_image = b'ANDROID!'.ljust(16 * 1024 * 1024, b'\0')
            (kernel / filename).write_bytes(boot_image)
            (kernel / 'manifest.json').write_text(json.dumps({
                'schema': 1, 'model': 'shared', 'models': ['k2-plus', 'k2-pro'],
                'profile': 'standard', 'contains_printer_identity': False,
                'module_release': version, 'boot_image': filename,
                'files': {filename: hashlib.sha256(boot_image).hexdigest(),
                          'modules.tar': module_fixture(kernel, version)},
            }))

            # The filesystem build validates the ELF but does not run BusyBox.
            userspace = work / 'userspace'
            userspace.mkdir()
            busybox = userspace / 'busybox'
            subprocess.run(['arm-linux-gnueabihf-gcc', '-static', '-x', 'c', '-o', str(busybox), '-'],
                           input=b'int main(void) { return 0; }\n', check=True)
            (userspace / 'manifest.json').write_text(json.dumps({
                'contains_printer_identity': False, 'applets': rootfs_builder['APPLETS'],
                'files': {'busybox': hashlib.sha256(busybox.read_bytes()).hexdigest()},
            }))

            trial = work / 'trial'
            rootfs_builder['build'](kernel, userspace, trial)
            release = work / 'release'
            packager['build']('v-test', 'example/kernel-project', release,
                              kernel=kernel, trial_rootfs=trial, trial_model='k2-plus')
            packed_root = work / 'packaged.squashfs'
            with zipfile.ZipFile(release / 'kernel-test.zip') as bundle:
                self.assertEqual(bundle.read(filename), boot_image)
                manifest = json.loads(bundle.read('release.json'))
                packed_root.write_bytes(bundle.read('rootfs.squashfs'))

            self.check_packaged_screen(packed_root, manifest, support)
