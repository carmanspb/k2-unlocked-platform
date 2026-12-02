"""Check landscape rotation and framebuffer guards without display hardware."""
import ctypes
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which('cc'), 'native compiler required')
class ScreenUI(unittest.TestCase):
    def test_rotation_rendering_and_guard_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source = folder / 'screen.c'
            source.write_text('''#include <linux/fb.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>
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
 ui_splash(all+64,&v,&f,rgb,cw,"wifi");
 ui_map(20,20,cw,&nx,&ny);uint32_t pixel;
 memcpy(&pixel,all+64+ny*f.line_length+nx*4,4);
 if(pixel!=0x505050)return 6;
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
            library = folder / 'screen.so'
            subprocess.run(['cc', '-shared', '-fPIC', '-O2', '-Wall', '-Wextra', '-Werror',
                            str(source), '-o', str(library)], check=True)
            check = ctypes.CDLL(str(library)).check
            for clockwise in (0, 1):
                self.assertEqual(check(clockwise), 0)

    def test_bundled_asset_is_fixed_rgb_without_metadata(self):
        spec = importlib.util.spec_from_file_location('screen_assets', ROOT / 'compatibility-check/build/screen-assets.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(len(module.pixels()), 800 * 480 * 3)
