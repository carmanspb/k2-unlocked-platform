#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Build a pinned static ARM WPA2-only diagnostic supplicant; never installs it."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tarfile
ROOT=Path(__file__).resolve().parents[2]
VERSION='2.12'
WPA_SHA256='08e23937e16d0155e55cab2b51f51fbe10d80a1aa91c4e15442645059b737ef6'
NL_COMMIT='40493a655d8caa2ccf5206dde1e733abe2920432'
NL_SHA256='a3f0456006b72352f0ccc9a653eb2428a03bc3ff3c6987a858b0c060ac19b181'
ARCHIVES={'wpa_supplicant':WPA_SHA256,'libnl-tiny':NL_SHA256}


def digest(data):return hashlib.sha256(data).hexdigest()


def config():return (ROOT/'compatibility-check/runtime/diagnostic/wpa.config').read_bytes()


def checker(data):
    spec=importlib.util.spec_from_file_location('wpa_prepare',ROOT/'compatibility-check/support/prepare-diagnostic.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);module.check_static_arm(data)


def build(args):
    if args.jobs<1:raise ValueError('Jobs must be positive')
    for path,wanted in ((args.archive,WPA_SHA256),(args.libnl_archive,NL_SHA256)):
        if digest(path.read_bytes())!=wanted:raise ValueError('Supplicant source checksum mismatch')
    output=args.output.resolve();marker=output/'.k2-wpa-build'
    pin=digest(json.dumps(ARCHIVES,sort_keys=True).encode())
    if output.exists() and any(output.iterdir()):
        if not args.reuse or not marker.is_file() or marker.read_text().strip()!=pin:
            raise ValueError('Use a fresh output or this marked cache with --reuse')
    else:
        output.mkdir(parents=True,exist_ok=True)
        for path in (args.archive,args.libnl_archive):
            with tarfile.open(path) as archive:archive.extractall(output,filter='data')
        marker.write_text(pin+'\n')
    for path in (args.archive,args.libnl_archive):
        with tarfile.open(path) as archive:
            for member in archive.getmembers():
                if member.isfile() and (output/member.name).read_bytes()!=archive.extractfile(member).read():
                    raise ValueError('Cached source differs from the pinned archive')
    source=output/('wpa_supplicant-'+VERSION);nl=output/('libnl-tiny-'+NL_COMMIT);obj=output/'libnl-build'
    compiler=args.cross_compile+'gcc'
    env=dict(os.environ,SOURCE_DATE_EPOCH='0',LC_ALL='C')
    # Clear caller build overrides so host libraries/features cannot leak in.
    for key in ('CFLAGS','CPPFLAGS','LDFLAGS','LIBS','CXXFLAGS','PKG_CONFIG_PATH','MAKEFLAGS'):
        env.pop(key,None)
    flags=shlex.join(['-Os','-ffile-prefix-map='+str(output)+'=.','-fmacro-prefix-map='+str(output)+'=.'])
    subprocess.run(['cmake','-S',str(nl),'-B',str(obj),'-DCMAKE_SYSTEM_NAME=Linux',
                    '-DCMAKE_C_COMPILER='+compiler,'-DCMAKE_C_FLAGS='+flags],env=env,check=True)
    subprocess.run(['cmake','--build',str(obj),'--target','nl-tiny-static','--parallel',str(args.jobs)],env=env,check=True)
    wpa=source/'wpa_supplicant';(wpa/'.config').write_bytes(config())
    env.update(CFLAGS=flags+' -I'+shlex.quote(str(nl/'include')),LDFLAGS='-static -L'+shlex.quote(str(obj)))
    # Clean after config changes; an object built with another feature set is not reusable.
    subprocess.run(['make','-C',str(wpa),'clean'],env=env,check=True,stdout=subprocess.DEVNULL)
    subprocess.run(['make','-C',str(wpa),'wpa_supplicant','CC='+compiler,'PKG_CONFIG=false','-j'+str(args.jobs)],env=env,check=True)
    destination=output/'artifacts';destination.mkdir(exist_ok=True)
    binary=destination/'wpa_supplicant';shutil.copyfile(wpa/'wpa_supplicant',binary)
    subprocess.run([args.cross_compile+'strip','--strip-unneeded',str(binary)],check=True);binary.chmod(0o755)
    data=binary.read_bytes();checker(data)
    if str(output).encode() in data or str(ROOT).encode() in data:
        raise ValueError('Supplicant contains a local build path')
    manifest={'schema':1,'tool':'diagnostic-wpa','version':VERSION,'linkage':'static-arm',
              'scope':'Development WPA2-PSK/nl80211; none backend for offline control/configuration validation; RF unqualified.',
              'archives':ARCHIVES,'config_sha256':digest(config()),'build_script_sha256':digest(Path(__file__).read_bytes()),
              'compiler':subprocess.check_output([compiler,'-dumpfullversion'],text=True).strip(),
              'files':{'wpa_supplicant':digest(data)}}
    (destination/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    shutil.copyfile(source/'README',destination/'LICENSE-and-README.wpa_supplicant')
    print('Built static ARM diagnostic supplicant; no installation or wireless operation performed.')


def validate_manifest(m,data):
    if m.get('schema')!=1 or m.get('tool')!='diagnostic-wpa' or m.get('version')!=VERSION or m.get('linkage')!='static-arm' or m.get('archives')!=ARCHIVES:
        raise ValueError('Unsupported diagnostic supplicant provenance')
    if m.get('config_sha256')!=digest(config()) or m.get('build_script_sha256')!=digest(Path(__file__).read_bytes()):
        raise ValueError('Rebuild diagnostic supplicant after source/config changes')
    if not isinstance(m.get('files'),dict) or set(m['files'])!={'wpa_supplicant'}:
        raise ValueError('Unexpected diagnostic supplicant files')
    if not 1024<=len(data)<=2*1024*1024 or digest(data)!=m['files']['wpa_supplicant']:
        raise ValueError('Supplicant size or checksum mismatch')
    checker(data)


def load(folder):
    raw=(folder/'manifest.json').read_bytes();m=json.loads(raw)
    p=folder/'wpa_supplicant'
    if p.is_symlink() or not p.is_file() or not 1024<=p.stat().st_size<=2*1024*1024:
        raise ValueError('Invalid diagnostic supplicant binary')
    data=p.read_bytes();validate_manifest(m,data)
    return {'binary':data,'manifest_sha256':digest(raw),'manifest':m}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive',type=Path,required=True);parser.add_argument('--libnl-archive',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--reuse',action='store_true')
    parser.add_argument('--cross-compile',default='arm-linux-gnueabihf-');parser.add_argument('--jobs',type=int,default=4)
    build(parser.parse_args())
