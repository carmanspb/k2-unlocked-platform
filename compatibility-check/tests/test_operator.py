# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise bounded USB credentials, camera-mode preference and opt-in isolation."""
import ctypes
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which('cc'), 'native compiler required')
class OperatorInput(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        p = Path(cls.temp.name)
        (p/'test.c').write_text('#define main diagnostic_main\n#include "'+str(ROOT/'compatibility-check/runtime/diagnostic/network-input.c')+'"\n#undef main\n'
                                'int parse(char *s){char *a,*b;return envelope(s,&a,&b);}\n'
                                'int save(char *s,const char *p){return write_config(s,p);}\n')
        subprocess.run(['cc','-O2','-shared','-fPIC','-Wall','-Wextra','-Werror',str(p/'test.c'),'-o',str(p/'test.so')],check=True)
        cls.lib=ctypes.CDLL(str(p/'test.so'))
        cls.lib.parse.argtypes=[ctypes.c_char_p]
        cls.lib.save.argtypes=[ctypes.c_char_p,ctypes.c_char_p]
    @classmethod
    def tearDownClass(cls): cls.temp.cleanup()
    def test_valid_hex_envelope(self):
        for ssid in ('00','74657374','ab'*32):
            self.assertEqual(self.lib.parse(ctypes.create_string_buffer(('K2WIFI1 '+ssid+' '+'1'*64).encode())),0)
    def test_reject_injection_lengths_extra_fields_and_uppercase(self):
        for text in ('K2WIFI1 00 '+ '1'*63,'K2WIFI1 0 '+'1'*64,'K2WIFI1 '+'aa'*33+' '+'1'*64,
                     'K2WIFI1 00 '+'1'*64+' extra','K2WIFI1 00 '+'A'*64,'K2WIFI1 $(id) '+'1'*64,
                     'K2WIFI1 00 '+'1'*64+'\nupdate_config=1','reboot'):
            self.assertEqual(self.lib.parse(ctypes.create_string_buffer(text.encode())),-1)
    def test_configuration_is_private_never_overwrites_and_contains_no_shell(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'wpa.conf';line=b'K2WIFI1 74657374 '+b'1'*64
            self.assertEqual(self.lib.save(ctypes.create_string_buffer(line),str(p).encode()),0)
            self.assertEqual(p.stat().st_mode&0o777,0o600)
            self.assertIn('update_config=0',p.read_text())
            self.assertIn('proto=RSN',p.read_text())
            self.assertEqual(self.lib.save(ctypes.create_string_buffer(line),str(p).encode()),-1)
    def test_symlink_destination_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'link';target=Path(d)/'target';target.write_text('keep');p.symlink_to(target)
            self.assertEqual(self.lib.save(ctypes.create_string_buffer(b'K2WIFI1 00 '+b'1'*64),str(p).encode()),-1)
            self.assertEqual(target.read_text(),'keep')


@unittest.skipUnless(shutil.which('cc'), 'native compiler required')
class CameraModeSelection(unittest.TestCase):
    def test_discrete_mjpeg_is_preferred_for_advertised_1080p(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);source=p/'test.c'
            source.write_text('''#define ioctl fake_ioctl
#define main diagnostic_main
#include "'''+str(ROOT/'compatibility-check/runtime/diagnostic/peripherals.c')+'''"
#undef main
#include <stdarg.h>
int fake_ioctl(int fd,unsigned long command,...) {
 (void)fd; va_list ap;va_start(ap,command);void *arg=va_arg(ap,void*);va_end(ap);
 if(command==VIDIOC_ENUM_FMT){struct v4l2_fmtdesc *f=arg;if(f->index>1)return -1;f->pixelformat=f->index?V4L2_PIX_FMT_MJPEG:V4L2_PIX_FMT_YUYV;return 0;}
 if(command==VIDIOC_ENUM_FRAMESIZES){struct v4l2_frmsizeenum *s=arg;if(s->index)return -1;s->type=V4L2_FRMSIZE_TYPE_DISCRETE;s->discrete.width=1920;s->discrete.height=1080;return 0;}
 if(command==VIDIOC_ENUM_FRAMEINTERVALS){struct v4l2_frmivalenum *i=arg;if(i->index)return -1;i->type=V4L2_FRMIVAL_TYPE_DISCRETE;i->discrete.numerator=1;i->discrete.denominator=30;return 0;}
 return -1;
}
int main(void){uint32_t selected=0;struct v4l2_fract interval={0};modes(1,&selected,&interval);return selected!=V4L2_PIX_FMT_MJPEG||interval.numerator!=1||interval.denominator!=30;}
''')
            subprocess.run(['cc','-O2','-Wall','-Wextra','-Werror',str(source),'-o',str(p/'test')],check=True)
            result=subprocess.run([str(p/'test')],capture_output=True,text=True,check=True)
            self.assertIn('uvc-mode-enumeration-complete',result.stdout)


class OperatorIsolation(unittest.TestCase):
    def load(self,name,path):
        spec=importlib.util.spec_from_file_location(name,ROOT/path)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
    def test_operator_stage_requires_all_guarded_inputs(self):
        prepare=self.load('operator_prepare','compatibility-check/support/prepare-diagnostic.py')
        with self.assertRaises(ValueError):
            prepare.ramdisk(b'bb',b'logger',operator={'files':{},'input_binary':b'bad'})
        plain=prepare.ramdisk(b'bb',b'logger')[0]
        self.assertNotIn(b'operator-checks.enabled\0',plain)
        self.assertNotIn(b'network-check\0',plain)
    def test_host_accepts_same_fixed_envelope_and_rejects_extra_fields(self):
        import json
        host=self.load('operator_host','compatibility-check/developer/operator-host.py')
        self.assertEqual(host.envelope(json.dumps({'ssid_hex':'74657374','psk_hex':'1'*64})),b'K2WIFI1 74657374 '+b'1'*64+b'\n')
        for profile in ({'ssid_hex':'00','psk_hex':'1'*64,'command':'reboot'},
                        {'ssid_hex':'0','psk_hex':'1'*64},{'ssid_hex':[], 'psk_hex':'1'*64}):
            with self.assertRaises(ValueError):host.envelope(json.dumps(profile))
    def test_runtime_rejects_non_allowlisted_paths(self):
        runtime=self.load('operator_runtime','compatibility-check/developer/operator-diagnostic.py')
        for name in ('../secret','lib/../../secret','/lib/ld.so','lib/secret/password','wpa.conf'):
            with self.assertRaises(ValueError):runtime.validate_name(name)
