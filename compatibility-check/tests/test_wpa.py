# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Reject dynamic, tampered and unpinned diagnostic supplicant artifacts."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[2]


def module(name,path):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m


def elf(dynamic=False):
    data=bytearray(1024);data[:7]=b'\x7fELF\x01\x01\x01';struct.pack_into('<H',data,18,40)
    struct.pack_into('<I',data,28,52);struct.pack_into('<HH',data,42,32,1);struct.pack_into('<I',data,52,3 if dynamic else 1)
    return bytes(data)


class StaticSupplicant(unittest.TestCase):
    def setUp(self):self.builder=module('wpa_builder_test','compatibility-check/developer/build-wpa.py')
    def manifest(self,data):
        b=self.builder
        return {'schema':1,'tool':'diagnostic-wpa','version':b.VERSION,'linkage':'static-arm','archives':b.ARCHIVES,
                'config_sha256':b.digest(b.config()),'build_script_sha256':b.digest((ROOT/'compatibility-check/developer/build-wpa.py').read_bytes()),
                'files':{'wpa_supplicant':b.digest(data)}}
    def test_static_arm_artifact_and_operator_bundle(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);data=elf();m=self.manifest(data)
            (p/'wpa_supplicant').write_bytes(data);(p/'manifest.json').write_text(json.dumps(m))
            self.assertEqual(self.builder.load(p)['binary'],data)
            operator=module('operator_test','compatibility-check/developer/operator-diagnostic.py')
            wrapper={'schema':2,'kind':'static-wpa2-psk','sources':operator.sources(),
                     'files':m['files'],'supplicant_manifest':m}
            (p/'manifest.json').write_text(json.dumps(wrapper))
            result=operator.load(p)
            self.assertTrue(result['static']);self.assertEqual(set(result['files']),{'wpa_supplicant'})
    def test_dynamic_arm_and_modified_provenance_are_rejected(self):
        with self.assertRaises(ValueError):self.builder.validate_manifest(self.manifest(elf(True)),elf(True))
        data=elf();valid=self.manifest(data)
        for key in ('archives','config_sha256','build_script_sha256','version'):
            m=copy.deepcopy(valid);m[key]={} if key=='archives' else 'changed'
            with self.subTest(key=key),self.assertRaises(ValueError):self.builder.validate_manifest(m,data)
        with self.assertRaises(ValueError):self.builder.validate_manifest(valid,data+b'changed')
    def test_config_preserves_entropy_and_has_no_enterprise_or_ap_features(self):
        values={line.split('=',1)[0]:line.split('=',1)[1] for line in self.builder.config().decode().splitlines() if line and not line.startswith('#')}
        self.assertEqual(values['CONFIG_DRIVER_NL80211'],'y');self.assertEqual(values['CONFIG_CRYPTO'],'internal')
        for name in ('CONFIG_NO_RANDOM_POOL','CONFIG_EAP','CONFIG_WPS','CONFIG_AP','CONFIG_CTRL_IFACE_DBUS_NEW'):
            self.assertNotIn(name,values)

    def test_static_initramfs_contains_no_dynamic_runtime(self):
        from test_diagnostic import ArchiveFormat
        prepare=module('lean_prepare','compatibility-check/support/prepare-diagnostic.py')
        data=elf()
        wireless={'firmware':b'fixture-firmware','nvram':b'fixture-nvram','mac':'02:00:00:00:00:01'}
        operator={'files':{'wpa_supplicant':data},'input_binary':data,'static':True}
        archive,_=prepare.ramdisk(b'bb',b'logger',data,wireless,{'binary':data},data,operator)
        entries=ArchiveFormat().unpack(archive)
        self.assertIn('operator/static-supplicant',entries)
        self.assertEqual(entries['operator/wpa_supplicant'][1],data)
        self.assertNotIn('operator/lib/ld-linux-armhf.so.3',entries)
        self.assertFalse(any(name.startswith('operator/lib/lib') for name in entries))
