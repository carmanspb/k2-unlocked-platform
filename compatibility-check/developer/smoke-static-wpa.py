#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Exercise the actual ARM supplicant with synthetic files and no-driver control only."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
ROOT=Path(__file__).resolve().parents[2]


def smoke(args):
    spec=importlib.util.spec_from_file_location('wpa_builder',ROOT/'compatibility-check/developer/build-wpa.py')
    builder=importlib.util.module_from_spec(spec);spec.loader.exec_module(builder)
    artifact=builder.load(args.runtime);binary=(args.runtime/'wpa_supplicant').resolve()
    command=[str(args.qemu.resolve()),'-cpu','cortex-a7',str(binary)]
    help_text=subprocess.check_output(command+['-h'],timeout=5).decode()
    if 'wpa_supplicant v'+builder.VERSION not in help_text or 'nl80211 =' not in help_text or 'none =' not in help_text:
        raise ValueError('Unexpected static supplicant version or backends')
    with tempfile.TemporaryDirectory(prefix='k2-wpa-smoke-') as temporary:
        root=Path(temporary);global_socket=root/'global';client=root/'client'
        with (root/'control.log').open('wb') as log:
            process=subprocess.Popen(command+['-g'+str(global_socket)],stdin=subprocess.DEVNULL,stdout=log,stderr=log)
            try:
                deadline=time.monotonic()+5
                while not global_socket.exists() and process.poll() is None and time.monotonic()<deadline:time.sleep(.02)
                connection=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM);connection.settimeout(3)
                try:
                    connection.bind(str(client));connection.connect(str(global_socket))
                    connection.send(b'PING');pong=connection.recv(8192)==b'PONG\n'
                    connection.send(b'STATUS');status=connection.recv(8192)
                    connection.send(b'TERMINATE');terminated=connection.recv(8192)==b'OK\n'
                finally:connection.close()
                process.wait(timeout=5)
                if not pong or not terminated or process.returncode!=0 or status.startswith((b'FAIL',b'UNKNOWN')):raise ValueError('Static control-interface exchange failed: '+str((pong,terminated,process.returncode,status)))
            finally:
                if process.poll() is None:process.terminate();process.wait(timeout=5)
        results=[]
        for valid in (True,False):
            profile=root/('valid.conf' if valid else 'invalid.conf')
            psk='1'*(64 if valid else 63)
            text='ctrl_interface='+str(root/'ctrl')+'\nupdate_config=0\nnetwork={\nssid=74657374\npsk='+psk+'\nkey_mgmt=WPA-PSK\nproto=RSN\n}\n'
            profile.write_text(text);profile.chmod(0o600)
            result=subprocess.run(command+['-ddd','-Dnone','-ik2-offline','-c'+str(profile)],capture_output=True,timeout=5)
            output=(result.stdout+result.stderr).decode(errors='replace')
            parsed="id=0 ssid='test'" in output and 'Failed to read or parse configuration' not in output
            if parsed!=valid or profile.read_text()!=text:raise ValueError('Synthetic WPA2 parser/write-protection check failed')
            # A no-driver interface is deliberately not a network/association test.
            results.append({'valid_fixture':valid,'configuration_accepted':parsed,'configuration_unchanged':True})
    report={'schema':1,'emulated_cpu':'cortex-a7','static_ARM_help_and_backends':True,'global_control_PING_STATUS_TERMINATE':True,
            'synthetic_configuration_cases':results,'binary_sha256':artifact['manifest']['files']['wpa_supplicant'],
            'scope':'Actual ARM binary under user emulation; private Unix control socket and synthetic profiles; no real wireless interface, association, RF or printer validation.'}
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(report,indent=2)+'\n')
    print('Static ARM supplicant passed control and synthetic WPA2 configuration checks; wireless association remains unqualified.')


if __name__=='__main__':
    os.umask(0o077);parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime',type=Path,required=True);parser.add_argument('--qemu',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True);smoke(parser.parse_args())
