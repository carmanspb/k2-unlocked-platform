# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Boundaries for the package-based normal system builder."""
import argparse
import copy
import importlib.util
import io
import json
import os
import runpy
import subprocess
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
MDEV_FIXTURE = ('SUBSYSTEM=input;.*  root:input 0660\n'
                'video[0-9]+\troot:video 0660 >v4l/\n'
                'ttyACM[0-9]+\troot:dialout 0660 @ln -sf $MDEV modem\n')
spec = importlib.util.spec_from_file_location('alpine_build', ROOT / 'platform/build/build-alpine.py')
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
from linux_layout import configure_logging, configure_wifi_executor, configure_timezone, verify_timezone
from platform_services import write_early_splash_frame
from rootfs_layers import publish_rootfs, read_rootfs
from rootfs_tree import package_ownership


class AlpineBuild(unittest.TestCase):
    def test_ethernet_worker_waits_for_carrier_before_starting_dhcp(self):
        source = ROOT / 'platform/rootfs/profiles/system/network/k2-ethernet-dhcp'
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            carrier = folder / 'carrier'
            carrier.write_text('0\n')
            sleep = folder / 'sleep'
            sleep.write_text('#!/bin/sh\nprintf "1\\n" > "' + str(carrier) + '"\n')
            sleep.chmod(0o755)
            client = folder / 'udhcpc'
            client.write_text('#!/bin/sh\ncat "' + str(carrier) + '"\nprintf "%s\\n" "$@"\n')
            client.chmod(0o755)
            script = source.read_text().replace('/sys/class/net/eth0/carrier', str(carrier))
            script = script.replace('/sbin/udhcpc', str(client))
            env = dict(os.environ, PATH=f'{folder}:{os.environ["PATH"]}')
            result = subprocess.check_output(
                ['sh', '-c', script, 'ethernet-dhcp', '-x', 'hostname:k2'], text=True, env=env
            )
            self.assertEqual(result.splitlines(), [
                '1', '-f', '-S', '-R', '-p', '/var/run/udhcpc.eth0.pid', '-i', 'eth0',
                '-x', 'hostname:k2',
            ])

    def test_early_splash_uses_centered_first_animation_frame(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            write_early_splash_frame(target)
            data = (target / 'usr/share/k2-unlocked/early-splash.rgb').read_bytes()
            self.assertEqual(len(data), 800 * 480 * 3)
            bars = (target / 'usr/share/k2-unlocked/early-splash-bar.rgb').read_bytes()
            self.assertEqual(len(bars), 80 * 605 * 9 * 3)
            with Image.open(ROOT / 'platform/rootfs/profiles/system/assets/boot-splash.gif') as gif:
                gif.seek(0)
                self.assertEqual(data, gif.convert('RGB').tobytes())
                for index in (0, 20, 40, 60, 79):
                    gif.seek(index)
                    expected = gif.convert('RGB').crop((97, 384, 702, 393)).tobytes()
                    start = index * 605 * 9 * 3
                    self.assertEqual(bars[start:start + len(expected)], expected)
            def brightness(x):
                pixel = data[(388 * 800 + x) * 3:(388 * 800 + x) * 3 + 3]
                return sum(pixel)
            self.assertGreater(brightness(400), brightness(200))
            self.assertGreater(brightness(400), brightness(600))

    def test_early_splash_does_not_start_after_handoff(self):
        source = ROOT / 'platform/rootfs/profiles/system/openrc/k2-early-splash'
        with tempfile.TemporaryDirectory() as temporary:
            marker = Path(temporary) / 'handed-off'
            script = source.read_text().replace('/run/k2-early-splash-handed-off', str(marker))
            script += (
                "\ndefault_start() { echo started; }\n"
                "mark_service_inactive() { echo inactive; }\n"
                "start\n"
            )
            self.assertEqual(subprocess.check_output(['sh', '-c', script], text=True), 'started\n')
            marker.touch()
            self.assertEqual(subprocess.check_output(['sh', '-c', script], text=True), 'inactive\n')

    def test_lock_has_required_runtime_and_no_privileged_or_application_packages(self):
        lock = build.read_lock(build.LOCK)
        names = {item['name'] for item in lock['packages']}
        self.assertTrue({'apk-tools', 'openrc', 'dropbear', 'dropbear-openrc', 'openssh-sftp-server',
                         'ifupdown-ng', 'wpa_supplicant', 'chrony', 'nano',
                         'zip', 'unzip', 'ca-certificates', 'python3', 'nginx', 'nginx-openrc',
                         'libsodium', 'tzdata', 'libjpeg-turbo', 'openblas', 'libgfortran',
                         'py3-numpy', 'py3-scipy', 'py3-typing-extensions', 'py3-pillow',
                         'py3-tornado', 'py3-yaml', 'py3-zeroconf', 'ffmpeg', 'wireless-tools', 'util-linux-misc'} <= names)
        self.assertIn('util-linux-misc', lock['requested'])
        self.assertIn('kexec-tools', lock['requested'])
        self.assertIn('dosfstools', lock['requested'])
        self.assertTrue({'kexec-tools', 'musl', 'xz-libs', 'zlib', 'zstd-libs'} <= names)
        self.assertFalse({'sudo', 'busybox-suid', 'klipper', 'moonraker', 'systemd'} & names)

    def test_shipped_packages_are_pinned_without_blocking_new_apps(self):
        world = build.pinned_world({'musl': '1.2.6-r3', 'apk-tools': '3.0.11-r0'})
        self.assertEqual(world, {'musl=1.2.6-r3', 'apk-tools=3.0.11-r0'})
        self.assertNotIn('nano', world)

    def test_apk_runtime_probe_does_not_require_a_selected_system_timezone(self):
        # The APK stage has tzdata, but /etc time-zone selection belongs to Linux base.
        probe = build.PYTHON_PROBE.split('import numpy', 1)[0]
        with patch('ctypes.CDLL'), \
                patch('pathlib.Path.read_text', side_effect=FileNotFoundError), \
                patch('pathlib.Path.read_bytes', side_effect=FileNotFoundError):
            exec(probe, {})

    def test_python_runtime_must_match_locked_version_architecture_and_normal_gil(self):
        lock = build.read_lock(build.LOCK)
        version = next(item['version'].split('-r')[0] for item in lock['packages'] if item['name'] == 'python3')
        info = {'version': version, 'abi': 'cpython-' + ''.join(version.split('.')[:2]) + '-arm-linux-musleabihf',
                'pointer_bytes': 4, 'gil_disabled': 0, 'zip_sqlite_threads_tls_checked': True}
        build.check_python_runtime(info, lock)
        for change in ({'version': '3.9.12'}, {'abi': 'cpython-314-x86_64-linux-gnu'},
                       {'pointer_bytes': 8}, {'gil_disabled': 1}, {'zip_sqlite_threads_tls_checked': False}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                build.check_python_runtime(dict(info, **change), lock)

    def test_sftp_runtime_checks_dropbear_path_and_helper_operations(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            daemon = target / 'usr/sbin/dropbear'
            daemon.parent.mkdir(parents=True)
            daemon.write_bytes(b'/usr/lib/ssh/sftp-server\0')
            with (patch.object(build, 'guest_command', side_effect=lambda *a: a[4]),
                  patch.object(build.subprocess, 'check_output', return_value='open\nclose\nread\nwrite\n') as query):
                build.verify_sftp_runtime(None, None, target, None, {})
                self.assertEqual(query.call_args.args[0], ['/usr/lib/ssh/sftp-server', '-Q', 'requests'])
                query.return_value = 'open\nclose\nread\n'
                with self.assertRaisesRegex(ValueError, 'file-transfer operations'):
                    build.verify_sftp_runtime(None, None, target, None, {})
                query.reset_mock()
                daemon.write_bytes(b'/wrong/path/sftp-server\0')
                with self.assertRaisesRegex(ValueError, 'subsystem path'):
                    build.verify_sftp_runtime(None, None, target, None, {})
                query.assert_not_called()

    def test_runtime_rejects_unusable_kexec_before_media_probes(self):
        commands = []

        def run(argv, **kwargs):
            commands.append(argv)
            if argv == ['/usr/sbin/kexec', '--version']:
                raise subprocess.CalledProcessError(127, argv)

        def guest(proot, qemu, target, cache, argv):
            return argv

        with patch.object(build, 'guest_command', side_effect=guest), \
                patch.object(build, 'check_python_runtime'), \
                patch.object(build.subprocess, 'check_output', return_value='{}') as output, \
                patch.object(build.subprocess, 'run', side_effect=run):
            with self.assertRaises(subprocess.CalledProcessError):
                build.verify_runtime(argparse.Namespace(wheelhouse=None), {}, None, None,
                                     None, None, None, {})
            self.assertIn(['/usr/sbin/kexec', '--version'], commands)
            self.assertEqual(output.call_count, 1)

    def test_lock_rejects_missing_dependencies_wrong_arch_duplicates_and_paths(self):
        lock = build.read_lock(build.LOCK)
        variants = []
        value = copy.deepcopy(lock)
        value['packages'][0]['arch'] = 'aarch64'
        variants.append(value)
        value = copy.deepcopy(lock)
        value['packages'].append(value['packages'][0])
        variants.append(value)
        value = copy.deepcopy(lock)
        value['requested'].append('missing-package')
        variants.append(value)
        value = copy.deepcopy(lock)
        value['base']['file'] = '../outside'
        variants.append(value)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'lock.json'
            for value in variants:
                path.write_text(json.dumps(value))
                with self.assertRaises(ValueError):
                    build.read_lock(path)

    def test_cache_rejects_corrupt_inputs_and_symlinks_without_network(self):
        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary)
            file = cache / 'input.apk'
            file.write_bytes(b'locked input')
            item = dict(file=file.name, sha256=build.digest(file), url='https://invalid.example/input.apk')
            self.assertEqual(build.cached(item, cache, False), file)
            file.write_bytes(b'corruption')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                build.cached(item, cache, False)
            file.unlink()
            file.symlink_to(cache / 'elsewhere')
            with self.assertRaisesRegex(ValueError, 'symlink'):
                build.cached(item, cache, False)

    def test_cache_download_verifies_before_publishing_and_can_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = directory / 'source.apk'
            source.write_bytes(b'locked input')
            item = dict(file='input.apk', sha256=build.digest(source), url=source.as_uri())
            with self.assertRaisesRegex(ValueError, 'checksum'):
                build.cached(dict(item, sha256='0' * 64), directory, True)
            self.assertEqual(list(directory.iterdir()), [source])
            cached = build.cached(item, directory, True)
            self.assertEqual(cached.read_bytes(), source.read_bytes())
            cached.write_bytes(b'same filename from the previous Alpine branch')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                build.cached(dict(item, sha256='0' * 64), directory, True)
            self.assertEqual(cached.read_bytes(), b'same filename from the previous Alpine branch')
            self.assertEqual(build.cached(item, directory, True), cached)
            self.assertEqual(cached.read_bytes(), source.read_bytes())
            source.unlink()
            self.assertEqual(build.cached(item, directory, False), cached)

    def test_cache_retries_interrupted_https_fetch(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            source = directory / 'source.apk'
            source.write_bytes(b'locked input')
            item = dict(file='input.apk', sha256=build.digest(source), url=source.as_uri())
            with source.open('rb') as response, patch(
                    'shared.build_cache.urllib.request.urlopen',
                    side_effect=[URLError('unexpected TLS EOF'), response]) as fetch, patch(
                    'shared.build_cache.time.sleep') as pause:
                self.assertEqual(build.cached(item, directory, True).read_bytes(), b'locked input')
            self.assertEqual(fetch.call_count, 2)
            pause.assert_called_once_with(1)

    def test_extract_accepts_target_links_but_refuses_traversal(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            archive = base / 'rootfs.tar'
            with tarfile.open(archive, 'w') as out:
                link = tarfile.TarInfo('bin/sh')
                link.type, link.linkname = tarfile.SYMTYPE, '/bin/busybox'
                out.addfile(link)
            target = base / 'target'
            target.mkdir()
            build.extract_base(archive, target)
            self.assertEqual(os.readlink(target / 'bin/sh'), '/bin/busybox')
            with tarfile.open(archive, 'w') as out:
                item = tarfile.TarInfo('../escaped')
                item.size = 1
                out.addfile(item, io.BytesIO(b'x'))
            with self.assertRaises(tarfile.FilterError):
                build.extract_base(archive, target)
            self.assertFalse((base / 'escaped').exists())

    def test_layer_requires_matching_profile_version_and_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            archive = workspace / 'input.tar'
            archive.write_bytes(b'exported rootfs')
            folder = workspace / 'alpine'
            version = '0.1.0-alpha.1'
            publish_rootfs(archive, dict(schema=1, profile='k2-alpine', contains_credentials=False,
                                         contains_printer_identity=False), folder, version)
            exported, _ = read_rootfs(folder, 'k2-alpine', version)
            for profile, other_version in (('k2-linux-base', version), ('k2-alpine', '0.1.1')):
                with self.subTest(profile=profile, version=other_version), self.assertRaises(ValueError):
                    read_rootfs(folder, profile, other_version)
            exported.write_bytes(b'corrupted rootfs')
            with self.assertRaises(ValueError):
                read_rootfs(folder, 'k2-alpine', version)

    def configure_network_executor_fixtures(self, target):
        executor = target / 'usr/libexec/ifupdown-ng/wifi'
        executor.parent.mkdir(parents=True)
        executor.write_text(
            '#!/bin/sh\n'
            'start() {\n'
            '\tif use_supplicant; then\n'
            '\t\t/sbin/wpa_supplicant $WPA_SUPPLICANT_OPTS\n'
            '\tfi\n}\n'
        )
        executor.chmod(0o755)
        (executor.parent / 'dhcp').write_text(
            '#!/bin/sh\n'
            '\t\t${MOCK} /sbin/udhcpc -b -R -p /var/run/udhcpc.$IFACE.pid -i $IFACE $optargs\n'
        )

    def configure_base_fixture(self, target):
        for folder in ('etc/init.d', 'etc/network', 'etc/apk', 'etc/conf.d', 'etc/nginx/http.d', 'var/log'):
            (target / folder).mkdir(parents=True)
        services = ('devfs', 'dmesg', 'mdev', 'hwdrivers', 'modules', 'sysctl',
                    'hostname', 'loopback', 'bootmisc', 'syslog', 'klogd', 'networking',
                    'chronyd', 'killprocs', 'mount-ro', 'localmount')
        for name in services:
            (target / 'etc/init.d' / name).write_text('packaged service\n')
        (target / 'etc/mdev.conf').write_text(MDEV_FIXTURE)
        zone = target / 'usr/share/zoneinfo/Etc/UTC'
        zone.parent.mkdir(parents=True, exist_ok=True)
        zone.write_bytes(b'TZif' + bytes(40))
        self.configure_network_executor_fixtures(target)
        (target / 'etc/passwd').write_text('root:x:0:0:root:/root:/bin/sh\nchrony:x:100:101:NTP:/dev/null:/bin/sh\n')
        (target / 'etc/group').write_text('root:x:0:root\nchrony:x:101:chrony\n'
                                               'dialout:x:20:root\n'
                                               'video:x:27:root\ninput:x:97:\n')
        (target / 'etc/shadow').write_text('root::20000:0:99999:7:::\nchrony:*:20000:0:99999:7:::\n')
        (target / 'var/log/apk.log').write_text('build timestamp\n')
        (target / 'etc/nginx/nginx.conf').write_text(
            'error_log /var/log/nginx/error.log warn;\n'
            'http {\n\taccess_log /var/log/nginx/access.log main;\n}\n')
        default_site = target / 'etc/nginx/http.d/default.conf'
        default_site.write_text('server { listen 80 default_server; }\n')
        build.configure_alpine(target, {'openrc', 'dropbear'})
        linux_base = runpy.run_path(str(ROOT / 'platform/build/build-linux-base.py'))
        platform = runpy.run_path(str(ROOT / 'platform/build/build-platform.py'))
        linux_base['configure'](target, None)
        for name in ('k2-minimal-storage', 'k2-minimal-ssh', 'dropbear'):
            self.assertFalse(os.path.lexists(target / 'etc/runlevels/default' / name))
        for name in ('k2-minimal-storage', 'k2-minimal-ssh'):
            self.assertFalse((target / 'etc/init.d' / name).exists())
        self.assertTrue((target / 'etc/runlevels/default/networking').is_symlink())
        self.assertFalse((target / 'etc/conf.d/networking').exists())
        self.assertFalse((target / 'etc/k2-unlocked/default-root.sha512').exists())
        self.assertFalse((target / 'etc/modprobe.d/k2-radio.conf').exists())
        self.assertEqual((target / 'etc/runlevels/boot/localmount').readlink(),
                         Path('/etc/init.d/localmount'))
        self.assertFalse((target / 'etc/init.d/k2-startup-checker').exists())
        self.assertFalse((target / 'usr/libexec/k2-unlocked/trial-storage').exists())
        return default_site, platform

    def test_linux_base_installs_and_tracks_wifi_readiness_hook(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            self.configure_base_fixture(target)
            hook = target / 'etc/network/if-pre-up.d/k2-wifi-ready'
            source = ROOT / 'platform/rootfs/profiles/system/network/k2-wifi-ready'
            self.assertEqual(hook.read_bytes(), source.read_bytes())
            self.assertEqual(hook.stat().st_mode & 0o777, 0o755)
            with patch('derive_rootfs.build_layer') as layer:
                runpy.run_path(str(ROOT / 'platform/build/build-linux-base.py'), run_name='__main__')
            self.assertIn(source, layer.call_args.args[-1])

    def test_linux_base_installs_and_tracks_network_startup_guard(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            self.configure_base_fixture(target)
            source = ROOT / 'platform/rootfs/profiles/system/network/k2-network-ready'
            guard = target / 'usr/libexec/k2-unlocked/network-ready'
            self.assertEqual(guard.read_bytes(), source.read_bytes())
            self.assertEqual(guard.stat().st_mode & 0o777, 0o755)
            with patch('derive_rootfs.build_layer') as layer:
                runpy.run_path(str(ROOT / 'platform/build/build-linux-base.py'), run_name='__main__')
            self.assertIn(source, layer.call_args.args[-1])

    def test_linux_base_installs_and_tracks_beeper_device_hook(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            self.configure_base_fixture(target)
            source = ROOT / 'platform/rootfs/profiles/system/devices/k2-beeper-device'
            hook = target / 'usr/libexec/k2-unlocked/beeper-device'
            self.assertEqual(hook.read_bytes(), source.read_bytes())
            self.assertEqual(hook.stat().st_mode & 0o777, 0o755)
            rules = (target / 'etc/mdev.conf').read_text().splitlines()
            default = rules.index('SUBSYSTEM=input;.*  root:input 0660')
            self.assertEqual(rules[default - 1],
                             'SUBSYSTEM=input;(input/)?event[0-9]+\troot:input 0660 '
                             '@/usr/libexec/k2-unlocked/beeper-device')
            self.assertEqual((target / 'etc/runlevels/sysinit/mdev').readlink(),
                             Path('/etc/init.d/mdev'))
            with patch('derive_rootfs.build_layer') as layer:
                runpy.run_path(str(ROOT / 'platform/build/build-linux-base.py'), run_name='__main__')
            self.assertIn(source, layer.call_args.args[-1])

    def test_beeper_device_access_is_limited_to_native_platform_drivers(self):
        source = ROOT / 'platform/rootfs/profiles/system/devices/k2-beeper-device'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for folder in ('dev/input', 'sys/class/input', 'sys/bus/platform/drivers/pwm-beeper',
                           'sys/bus/platform/drivers/gpio-beeper', 'sys/bus/usb/drivers/usbhid'):
                (root / folder).mkdir(parents=True)
            script = source.read_text().replace('/dev/', f'{root}/dev/')
            script = script.replace('/sys/', f'{root}/sys/').replace('[ -c ', '[ -f ')
            chgrp = root / 'chgrp'
            chgrp.write_text('#!/bin/sh\nprintf "%s\n" "$@"\n')
            chgrp.chmod(0o755)
            cases = [('event0', 'pwm-beeper', True), ('event8', 'gpio-beeper', True),
                     ('event9', 'usbhid', False), ('event5x', 'pwm-beeper', False),
                     ('mouse0', 'gpio-beeper', False)]
            for name, driver, allowed in cases:
                parent = root / 'sys/class/input' / name / 'device/device'
                parent.mkdir(parents=True)
                bus = 'usb' if driver == 'usbhid' else 'platform'
                (parent / 'driver').symlink_to(root / f'sys/bus/{bus}/drivers/{driver}')
                (root / 'dev/input' / name).touch()
                env = dict(os.environ, PATH=f'{root}:{os.environ["PATH"]}', MDEV=f'input/{name}')
                env.pop('ACTION', None)
                expected = ['klipper', str(root / 'dev/input' / name)] if allowed else []
                self.assertEqual(subprocess.check_output(['sh', '-c', script], env=env,
                                                         text=True).splitlines(), expected)
                self.assertEqual(subprocess.check_output(['sh', '-c', script], env=dict(env, ACTION='remove'),
                                                         text=True), '')
            # Bare names during coldplug and hotplug are both supported.
            env.update(MDEV='event0', ACTION='add')
            self.assertEqual(subprocess.check_output(['sh', '-c', script], env=env, text=True).splitlines(),
                             ['klipper', str(root / 'dev/input/event0')])
            (root / 'dev/input/event0').unlink()
            self.assertEqual(subprocess.check_output(['sh', '-c', script], env=env, text=True), '')
            (root / 'dev/input/event0').symlink_to(root / 'dev/input/event8')
            self.assertEqual(subprocess.check_output(['sh', '-c', script], env=env, text=True), '')

    def test_linux_base_installs_and_tracks_chamber_camera_hook(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            self.configure_base_fixture(target)
            source = ROOT / 'platform/rootfs/profiles/system/devices/k2-video-device'
            hook = target / 'usr/libexec/k2-unlocked/video-device'
            self.assertEqual(hook.read_bytes(), source.read_bytes())
            self.assertEqual(hook.stat().st_mode & 0o777, 0o755)
            self.assertIn('*/usr/libexec/k2-unlocked/video-device',
                          (target / 'etc/mdev.conf').read_text())
            with patch('derive_rootfs.build_layer') as layer:
                runpy.run_path(str(ROOT / 'platform/build/build-linux-base.py'), run_name='__main__')
            self.assertIn(source, layer.call_args.args[-1])

    def test_camera_roles_follow_host_and_usb_port(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for folder in ('dev', 'run', 'sys/class/video4linux', 'sys/bus/usb/drivers/uvcvideo'):
                (root / folder).mkdir(parents=True)
            hook = (ROOT / 'platform/rootfs/profiles/system/devices/k2-video-device').read_text()
            hook = hook.replace('/sys/', temporary + '/sys/').replace('/dev/', temporary + '/dev/')
            hook = hook.replace('/run/', temporary + '/run/').replace('[ -c ', '[ -f ')
            for index, host, port in [(0, 4200000, '1.2'), (1, 4200000, '1.3'), (2, 4101000, '1')]:
                video = root / 'sys/class/video4linux' / f'video{index}'
                video.mkdir()
                (root / 'dev' / video.name).touch()
                (video / 'index').write_text('0')
                usb = root / 'sys' / f'{host}.usb' / port
                (usb / 'interface').mkdir(parents=True)
                (usb / 'interface/driver').symlink_to(root / 'sys/bus/usb/drivers/uvcvideo')
                (video / 'device').symlink_to(usb / 'interface')
                (usb / 'idVendor').write_text('32e6' if index == 0 else '1d6c')
                (usb / 'idProduct').write_text('9221' if index == 0 else '0103')
                (usb / 'devpath').write_text(port)
            subprocess.run(['sh', '-c', hook], check=True)
            self.assertEqual((root / 'dev/k2-chamber-camera').resolve(), root / 'dev/video2')
            nozzle = root / 'dev/k2-nozzle-camera'
            self.assertEqual(nozzle.resolve(), root / 'dev/video0')
            subprocess.run(['sh', '-c', 'ACTION=remove MDEV=video0\n' + hook], check=True)
            self.assertFalse(nozzle.is_symlink())
            (root / 'sys/4200000.usb/1.2/idProduct').write_text('0001')
            subprocess.run(['sh', '-c', hook], check=True)
            self.assertFalse(nozzle.is_symlink())
            (root / 'dev/video1').unlink()
            subprocess.run(['sh', '-c', hook], check=True)
            self.assertEqual((root / 'dev/k2-chamber-camera').resolve(), root / 'dev/video2')
            self.check_pro_modes(root, hook, nozzle)

    def check_pro_modes(self, root, hook, nozzle):
        dt = root / 'sys/firmware/devicetree/base'
        dt.mkdir(parents=True)
        (dt / 'compatible').write_bytes(b'creality,k2pro\0')
        host = root / 'sys/4101000.usb/1'
        (host / 'speed').write_text('480')
        (host / 'idProduct').write_text('abcd')
        modes = root / 'sys/class/video4linux/video2/k2_camera_modes'
        modes.write_text('h264-1080p15 ')
        subprocess.run(['sh', '-c', hook], check=True)
        self.assertFalse((root / 'dev/k2-chamber-camera').is_symlink())
        modes.write_text('h264-720p15 ')
        (root / 'sys/class/video4linux/video0/k2_camera_modes').write_text('mjpg-1200p')
        subprocess.run(['sh', '-c', hook], check=True)
        self.assertEqual((root / 'dev/k2-chamber-camera').resolve(), root / 'dev/video2')
        self.assertEqual(nozzle.resolve(), root / 'dev/video0')
        (host / 'idProduct').write_text('0103')
        (root / 'dev/video0').unlink()
        (root / 'sys/4101000.usb').rename(root / 'sys/other.usb')
        link = root / 'sys/class/video4linux/video2/device'
        link.unlink()
        link.symlink_to(root / 'sys/other.usb/1/interface')
        subprocess.run(['sh', '-c', hook], check=True)
        self.assertEqual((root / 'dev/k2-chamber-camera').resolve(), root / 'dev/video2')
        self.assertFalse(nozzle.is_symlink())

    def base_camera_alias_fixture(self, root):
        for folder in ('dev', 'run', 'sys/class/video4linux/video0',
                       'sys/bus/usb/drivers/uvcvideo', 'sys/firmware/devicetree/base'):
            (root / folder).mkdir(parents=True)
        hook = (ROOT / 'platform/rootfs/profiles/system/devices/k2-video-device').read_text()
        hook = hook.replace('/sys/', str(root) + '/sys/').replace('/dev/', str(root) + '/dev/')
        hook = hook.replace('/run/', str(root) + '/run/').replace('[ -c ', '[ -f ')
        video = root / 'sys/class/video4linux/video0'
        (root / 'dev/video0').touch()
        index = video / 'index'
        index.write_text('0')
        usb = root / 'sys/4101000.usb/1'
        (usb / 'interface').mkdir(parents=True)
        (usb / 'interface/driver').symlink_to(root / 'sys/bus/usb/drivers/uvcvideo')
        (video / 'device').symlink_to(usb / 'interface')
        (usb / 'idVendor').write_text('a108')
        (usb / 'idProduct').write_text('2240')
        (usb / 'speed').write_text('480')
        (usb / 'devpath').write_text('1')
        return hook, video, usb, index

    def test_base_camera_alias_requires_exact_identity_and_direct_720p15_mode(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            hook, video, usb, index = self.base_camera_alias_fixture(root)
            dt = root / 'sys/firmware/devicetree/base/compatible'
            modes = video / 'k2_camera_modes'
            chamber = root / 'dev/k2-chamber-camera'

            def check(selected):
                subprocess.run(['sh', '-c', hook], check=True)
                if selected:
                    self.assertEqual(chamber.resolve(), root / 'dev/video0')
                else:
                    self.assertFalse(chamber.is_symlink())

            for identity, stream, expected in (
                (b'creality,k2\0allwinner,sun8i-t113s\0', 'h264-720p15', True),
                (b'creality,k2\0', 'h264-1080p15', False),
                (b'creality,k2\0', 'h264-720p15x', False),
                (b'creality,k2-unknown\0', 'h264-720p15', False),
                (b'creality,k2pro\0', 'h264-720p15', True),
                (b'creality,k2pro\0', 'h264-1080p15', False),
                (b'creality,k2plus\0', 'h264-720p15', False),
                (b'creality,k2plus\0', 'h264-1080p15', True),
            ):
                with self.subTest(identity=identity, stream=stream):
                    dt.write_bytes(identity)
                    modes.write_text(stream)
                    check(expected)
            dt.write_bytes(b'creality,k2\0')
            modes.write_text('h264-720p15')
            for entry, rejected, valid in ((usb / 'speed', '12', '480'),
                                           (usb / 'devpath', '1.2', '1'),
                                           (index, '1', '0')):
                with self.subTest(entry=entry.name):
                    entry.write_text(rejected)
                    check(False)
                    entry.write_text(valid)
                    check(True)
            # Preserve the known legacy VID:PID fallback even with no mode file.
            (usb / 'idVendor').write_text('1d6c')
            (usb / 'idProduct').write_text('0103')
            modes.unlink()
            check(True)

    def test_linux_base_installs_and_tracks_cartographer_hotplug_hook(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            self.configure_base_fixture(target)
            source = ROOT / 'platform/rootfs/profiles/system/devices/k2-serial-device'
            hook = target / 'usr/libexec/k2-unlocked/serial-device'
            self.assertEqual(hook.read_bytes(), source.read_bytes())
            self.assertEqual(hook.stat().st_mode & 0o777, 0o755)
            self.assertIn('*/usr/libexec/k2-unlocked/serial-device',
                          (target / 'etc/mdev.conf').read_text())
            with patch('derive_rootfs.build_layer') as layer:
                runpy.run_path(str(ROOT / 'platform/build/build-linux-base.py'), run_name='__main__')
            self.assertIn(source, layer.call_args.args[-1])

    def test_linux_base_keeps_supplicant_profile_saves_private(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            self.configure_base_fixture(target)
            executor = target / 'usr/libexec/ifupdown-ng/wifi'
            self.assertEqual(executor.stat().st_mode & 0o777, 0o755)
            profile = target / 'profile.conf'
            profile.touch(mode=0o600)
            daemon = target / 'supplicant'
            # Model SAVE_CONFIG replacing the original file under the daemon's umask.
            daemon.write_text('#!/bin/sh\n: > "$1.tmp"\nmv "$1.tmp" "$1"\n')
            daemon.chmod(0o755)
            script = executor.read_text().replace('/sbin/wpa_supplicant', str(daemon))
            entrypoint = ('umask 022\nuse_supplicant() { return 0; }\n' +
                          'WPA_SUPPLICANT_OPTS="$1"\n' + script +
                          '\nstart\n: > "$2"\n')
            other_file = target / 'unrelated'
            subprocess.run(['sh', '-ec', entrypoint, 'wifi', str(profile), str(other_file)], check=True)
            self.assertEqual(profile.stat().st_mode & 0o777, 0o600)
            self.assertEqual(other_file.stat().st_mode & 0o777, 0o644)

    def test_fresh_timezone_seed_is_consistent_and_requires_packaged_tzdata(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            self.configure_base_fixture(target)
            verify_timezone(target)
            self.assertEqual((target / 'etc/timezone').read_text(), 'Etc/UTC\n')
            self.assertEqual((target / 'etc/timezone').stat().st_mode & 0o777, 0o644)
            self.assertEqual((target / 'etc/localtime').readlink(), Path('/usr/share/zoneinfo/Etc/UTC'))
            (target / 'usr/share/zoneinfo/Etc/UTC').unlink()
            with self.assertRaisesRegex(ValueError, 'UTC time-zone data'):
                configure_timezone(target)

    def test_linux_base_rejects_an_inconsistent_timezone_seed(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            self.configure_base_fixture(target)
            (target / 'etc/timezone').write_text('Wrong/Zone\n')
            with self.assertRaisesRegex(ValueError, 'time-zone configuration'):
                verify_timezone(target)

    def test_nginx_logs_use_independently_rotated_syslog_destinations(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            config = target / 'etc/nginx/nginx.conf'
            config.parent.mkdir(parents=True)
            (target / 'etc/conf.d').mkdir()
            config.write_text('error_log /var/log/nginx/error.log warn;\n'
                              'http {\n\taccess_log /var/log/nginx/access.log main;\n}\n')
            configure_logging(target)
            self.assertIn('error_log stderr crit;', config.read_text())
            self.assertIn('error_log syslog:server=unix:/dev/log,facility=daemon,tag=k2_nginx warn;',
                          config.read_text())
            self.assertIn('access_log syslog:server=unix:/dev/log,facility=local6,'
                          'tag=k2_nginx_access,severity=info main;', config.read_text())
            self.assertEqual((target / 'etc/syslog.conf').read_text(),
                             '*.*;local6.none /var/log/messages\nlocal6.* /var/log/nginx-access.log\n')
            self.assertEqual((target / 'etc/conf.d/syslog').read_text(), 'SYSLOGD_OPTS="-t -s 128 -b 2"\n')

    def test_nginx_log_patch_rejects_changed_alpine_defaults(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            config = target / 'etc/nginx/nginx.conf'
            config.parent.mkdir(parents=True)
            source = 'error_log /var/log/nginx/error.log warn;\naccess_log off;\n'
            config.write_text(source)
            with self.assertRaisesRegex(ValueError, 'Unexpected packaged nginx'):
                configure_logging(target)
            self.assertEqual(config.read_text(), source)
            self.assertFalse((target / 'etc/syslog.conf').exists())

    def test_wifi_executor_patch_rejects_unexpected_packaged_launch(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            executor = target / 'usr/libexec/ifupdown-ng/wifi'
            executor.parent.mkdir(parents=True)
            launch = '\t\t/sbin/wpa_supplicant $WPA_SUPPLICANT_OPTS\n'
            for source in ('other launch\n', launch * 2):
                with self.subTest(source=source):
                    executor.write_text(source)
                    with self.assertRaisesRegex(ValueError, 'Unexpected packaged'):
                        configure_wifi_executor(target)
                    self.assertEqual(executor.read_text(), source)

    def test_platform_rejects_mismatched_or_duplicate_base_versions(self):
        platform = runpy.run_path(str(ROOT / 'platform/build/build-platform.py'))
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            release = target / 'usr/lib/os-release'
            release.parent.mkdir(parents=True)
            with patch.dict(platform['configure'].__globals__, release_version=lambda: '2.0.3'):
                for stamps in ('K2_PLATFORM_VERSION="2.0.2"\n', 'K2_PLATFORM_VERSION="2.0.3"\n' * 2):
                    release.write_text(stamps)
                    with self.assertRaisesRegex(ValueError, 'conflicting Platform version'):
                        platform['configure'](target, None)
                    self.assertEqual(release.read_text(), stamps)

    def configure_platform_fixture(self, target, default_site, platform):
        release = target / 'usr/lib/os-release'
        release.parent.mkdir(parents=True, exist_ok=True)
        release.write_text('ID=alpine\nVERSION_ID=3.24.4\n')
        with patch.dict(platform['configure'].__globals__, install_helpers=lambda *_: {},
                        release_version=lambda: '0.1.0-alpha.2'):
            manifest = platform['configure'](target, argparse.Namespace(cc='unused'))
        self.assertEqual(release.read_text(), 'ID=alpine\nVERSION_ID=3.24.4\nK2_PLATFORM_VERSION="0.1.0-alpha.2"\n')
        self.assertNotIn('platform_services_sha256', manifest)
        self.assertEqual({path.name for path in (target / 'etc/init.d').glob('k2-*')},
                         {'k2-early-splash', 'k2-early-splash-handoff'})
        self.assertTrue((target / 'etc/runlevels/sysinit/k2-early-splash').is_symlink())
        self.assertTrue((target / 'etc/runlevels/boot/k2-early-splash-handoff').is_symlink())
        early_service = (target / 'etc/init.d/k2-early-splash').read_text()
        handoff = (target / 'etc/init.d/k2-early-splash-handoff').read_text()
        self.assertIn('need devfs', early_service)
        self.assertIn('before mdev hwdrivers', early_service)
        self.assertIn('command_background=true', early_service)
        self.assertIn('before k2-bootsplash', handoff)
        self.assertIn('/etc/init.d/k2-early-splash handoff', handoff)
        for level in ('boot', 'default'):
            expected = {'k2-early-splash-handoff'} if level == 'boot' else set()
            self.assertEqual({path.name for path in (target / 'etc/runlevels' / level).glob('k2-*')}, expected)
        for name in ('k2-minimal-storage', 'k2-minimal-ssh'):
            self.assertFalse(os.path.lexists(target / 'etc/runlevels/default' / name))
        self.assertFalse((target / 'etc/conf.d/networking').exists())
        self.assertFalse(default_site.exists())
        nginx_temp = target / 'etc/nginx/http.d/00-k2-scratch.conf'
        self.assertEqual(nginx_temp.read_text().splitlines(), [
            f'{name}_temp_path /mnt/UDISK/.k2-unlocked/scratch/nginx/{name};'
            for name in ('client_body', 'fastcgi', 'proxy', 'scgi', 'uwsgi')
        ])

    def verify_service_accounts_and_banner(self, target):
        self.assertIn('chrony:x:100:101:NTP:/dev/null:/sbin/nologin', (target / 'etc/passwd').read_text())
        self.assertIn('root:x:0:0:root:/root:/bin/sh', (target / 'etc/passwd').read_text())
        for name, number in {'klipper': 410, 'moonraker': 411, 'touchscreen': 412,
                             'camera': 413, 'creality-bridge': 414}.items():
            self.assertIn(f'{name}:x:{number}:{number}:{name}:/dev/null:/sbin/nologin',
                          (target / 'etc/passwd').read_text().splitlines())
            member = 'moonraker' if name == 'klipper' else ''
            self.assertIn(f'{name}:x:{number}:{member}',
                          (target / 'etc/group').read_text().splitlines())
            self.assertIn(f'{name}:!:0:0:99999:7:::', (target / 'etc/shadow').read_text().splitlines())
        groups = dict((fields[0], set(fields[3].split(',')))
                      for fields in (line.split(':') for line
                                     in (target / 'etc/group').read_text().splitlines()))
        self.assertEqual(groups['k2-config'],
                         {'klipper', 'moonraker', 'touchscreen', 'camera', 'creality-bridge'})
        self.assertEqual(groups['dialout'], {'root', 'klipper'})
        self.assertEqual(groups['video'], {'root', 'camera', 'touchscreen'})
        self.assertEqual(groups['input'], {'touchscreen'})
        self.assertTrue(all(row.split(':')[1] == '!' for row in (target / 'etc/shadow').read_text().splitlines()))
        self.assertNotIn('getty', (target / 'etc/inittab').read_text())
        banner = (target / 'etc/motd').read_text()
        self.assertIn('\x1b[1;36m██', banner)
        self.assertIn('\x1b[1;97mFully open • Tuned for Efficiency • Community driven\x1b[0m', banner)
        lines = banner.splitlines()
        title_width = max(len(line.removeprefix('\x1b[1;36m').removesuffix('\x1b[0m'))
                          for line in lines[1:6])
        divider = lines[8]
        self.assertEqual(divider.strip(), '─' * (title_width * 3 // 4))
        self.assertLessEqual(abs((len(divider) - len(divider.lstrip())) - (title_width - len(divider))), 1)
        self.assertNotIn('CFS', banner)
        self.assertNotIn('K2 Plus', banner)
        self.assertNotIn('setup-alpine', banner)
        footer = (target / 'etc/profile.d/50-k2-login.sh').read_text()
        self.assertIn("PS1='\\u@\\h:\\w\\$ '", footer)
        self.assertIn('Based on Alpine Linux $(cat /etc/alpine-release)', footer)
        self.assertIn('Linux kernel $(uname -r)', footer)
        self.assertLess(footer.index('Linux kernel'), footer.index('Guides: https://k2unlocked.org/'))

    def verify_platform_layout(self, target):
        self.assertFalse((target / 'etc/runlevels/default/dropbear').is_symlink())
        for service in ('k2-storage', 'k2-ssh', 'k2-startup-checker', 'k2-system', 'k2-data-layout',
                        'k2-network', 'k2-dev-wifi', 'k2-application-settings'):
            self.assertFalse((target / 'etc/init.d' / service).exists())
        self.assertEqual((target / 'etc/k2-unlocked/default-root.sha512').stat().st_mode & 0o777, 0o600)
        self.assertFalse(any((target / 'etc/k2-unlocked/defaults').iterdir()))
        self.assertFalse((target / 'usr/sbin/k2-bootsplash').exists())
        self.assertFalse((target / 'usr/share/k2-unlocked/boot-splash.gif').exists())
        self.assertTrue((target / 'etc/runlevels/sysinit/k2-early-splash').is_symlink())
        self.assertTrue((target / 'etc/runlevels/boot/k2-early-splash-handoff').is_symlink())
        self.assertTrue((target / 'etc/runlevels/sysinit/mdev').is_symlink())
        self.assertEqual((target / 'etc/k2-unlocked/image-profile').read_text(), 'system\n')
        for folder in ('usr/lib/k2-unlocked/klipper', 'usr/lib/k2-unlocked/moonraker',
                       'usr/lib/k2-unlocked/touchscreen', 'usr/lib/k2-unlocked/camera',
                       'usr/lib/k2-unlocked/creality-bridge', 'var/www/fluidd', 'var/www/mainsail'):
            self.assertEqual(list((target / folder).iterdir()), [])
            self.assertEqual((target / 'root' / Path(folder).name).readlink(), Path('/') / folder)
        self.assertEqual((target / 'root/printer_data').readlink(), Path('/mnt/UDISK/.k2-unlocked/printer_data'))
        self.assertEqual((target / 'root').stat().st_mode & 0o777, 0o700)
        self.assertEqual(list((target / 'mnt/UDISK').iterdir()), [])
        self.assertEqual((target / 'etc/apk/world').read_text(), 'dropbear\nopenrc\n')
        self.assertFalse((target / 'var/log/apk.log').exists())
        mounts = [line.split() for line in (target / 'etc/fstab').read_text().splitlines() if not line.startswith('#')]
        self.assertEqual([(row[0], row[1], row[2]) for row in mounts],
                         [('PARTLABEL=UDISK', '/mnt/UDISK', 'ext4'),
                          ('tmpfs', '/tmp', 'tmpfs'), ('tmpfs', '/var/log', 'tmpfs')])
        self.assertEqual(set(mounts[0][3].split(',')),
                         {'rw', 'nodev', 'nosuid', 'noexec', 'nofail'})
        self.assertIn('mode=1777', mounts[1][3])

    def test_sysctl_policy_masks_vendor_defaults_without_removing_hardening(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            vendor = target / 'usr/lib/sysctl.d/00-alpine.conf'
            vendor.parent.mkdir(parents=True)
            original = 'net.ipv6.conf.all.accept_redirects=0\nkernel.unprivileged_bpf_disabled=1\n'
            vendor.write_text(original)
            self.configure_base_fixture(target)
            profile = target / 'etc/sysctl.d/00-alpine.conf'
            settings = dict(line.split(' = ', 1) for line in profile.read_text().splitlines()
                            if line and not line.startswith('#'))
            self.assertEqual(vendor.read_text(), original)
            self.assertEqual(settings['net.ipv4.tcp_syncookies'], '1')
            self.assertEqual(settings['net.ipv4.conf.all.accept_redirects'], '0')
            self.assertEqual(settings['net.ipv4.conf.all.rp_filter'], '1')
            self.assertEqual(settings['fs.protected_hardlinks'], '1')
            self.assertEqual(settings['fs.protected_symlinks'], '1')
            self.assertEqual(settings['net.ipv6.conf.all.accept_redirects'], '0')
            self.assertEqual(settings['net.ipv6.conf.all.accept_source_route'], '0')
            self.assertEqual(settings['net.ipv6.conf.default.use_tempaddr'], '2')
            self.assertEqual(settings['net.ipv6.conf.all.use_tempaddr'], '2')
            self.assertFalse(any('bpf' in key for key in settings))
            self.assertEqual(profile.stat().st_mode & 0o777, 0o644)

    def test_configuration_keeps_service_accounts_but_disables_interactive_login(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            default_site, platform = self.configure_base_fixture(target)
            self.configure_platform_fixture(target, default_site, platform)
            self.verify_service_accounts_and_banner(target)
            self.verify_platform_layout(target)

    def test_export_normalizes_host_identity_and_times_and_preserves_links(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            target = base / 'target'
            target.mkdir()
            (target / 'lib/apk/db').mkdir(parents=True)
            (target / 'lib/apk/db/installed').write_text('')
            source = target / 'file'
            source.write_bytes(b'repeatable content')
            (target / 'link').symlink_to('/file')
            first, second = base / 'first.tar', base / 'second.tar'
            build.export_tar(target, first)
            os.utime(source, (123456, 123456))
            build.export_tar(target, second)
            self.assertEqual(build.digest(first), build.digest(second))
            with tarfile.open(first) as archive:
                for item in archive:
                    self.assertEqual((item.uid, item.gid, item.mtime, item.uname, item.gname), (0, 0, 0, '', ''))
                self.assertEqual(archive.getmember('link').linkname, '/file')

    def test_export_omits_build_inputs_and_normalizes_venv_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'target'
            database = target / 'lib/apk/db/installed'
            database.parent.mkdir(parents=True)
            database.touch()
            venv = target / 'usr/lib/k2-unlocked/venvs/klipper'
            venv.mkdir(parents=True)
            config = venv / 'pyvenv.cfg'
            config.write_text('include-system-site-packages = true\n')
            for path in (venv, venv.parent, venv.parent.parent):
                path.chmod(0o700)
            config.chmod(0o600)
            executable = venv / 'script'
            executable.touch()
            executable.chmod(0o700)
            library = venv / 'module.so'
            library.touch()
            library.chmod(0o660)
            for name in ('ffi.h', 'compile.c', 'cache.pyc'):
                (venv / name).touch()
            archive = root / 'rootfs.tar'
            build.export_tar(target, archive, omit=build.development_headers(target) + build.venv_build_files(target))
            with tarfile.open(archive) as tar:
                entry = tar.getmember(config.relative_to(target).as_posix())
                self.assertEqual((entry.uid, entry.gid, entry.mode), (0, 0, 0o644))
                for path in (venv, venv.parent, venv.parent.parent, executable):
                    self.assertEqual(tar.getmember(path.relative_to(target).as_posix()).mode, 0o755)
                self.assertEqual(tar.getmember(library.relative_to(target).as_posix()).mode, 0o644)
                self.assertFalse(any(path.endswith(('ffi.h', 'compile.c', 'cache.pyc')) for path in tar.getnames()))

    def test_runtime_probe_uses_the_exported_archive_without_reinstalling_wheels(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / 'rootfs.tar'
            with tarfile.open(archive, 'w') as output:
                entry = tarfile.TarInfo('runtime-marker')
                entry.size = 7
                output.addfile(entry, io.BytesIO(b'fixture'))
            observed = []
            def probe(args, lock, output, target, cache, proot, qemu, env):
                self.assertIsNone(args.wheelhouse)
                self.assertEqual(lock, {'fixture': True})
                self.assertEqual((target / 'runtime-marker').read_bytes(), b'fixture')
                observed.append(target)
            with patch.object(build, 'verify_runtime', side_effect=probe):
                build.verify_exported_runtime(archive, {'fixture': True}, root, None, None, None, {})
            self.assertEqual(len(observed), 1)
            self.assertFalse(observed[0].exists())

    def test_export_preserves_packaged_service_ownership_without_host_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            target = base / 'target'
            (target / 'lib/apk/db').mkdir(parents=True)
            database = target / 'lib/apk/db/installed'
            database.write_text('P:fixture\nF:var/lib/service\nM:100:101:750\nR:state\na:100:101:600\n')
            directory = target / 'var/lib/service'
            directory.mkdir(parents=True, mode=0o750)
            directory.chmod(0o750)
            (directory / 'state').write_bytes(b'fixture')
            archive = base / 'rootfs.tar'
            build.export_tar(target, archive)
            with tarfile.open(archive) as source:
                for name in ('var/lib/service', 'var/lib/service/state'):
                    item = source.getmember(name)
                    self.assertEqual((item.uid, item.gid, item.uname, item.gname), (100, 101, '', ''))
                self.assertEqual(source.getmember('var/lib/service').mode, 0o750)
                self.assertEqual(source.getmember('lib/apk/db/installed').uid, 0)
            for data in ('F:../outside\nM:100:101:750\n',
                         'F:var/lib/service\nM:100:101:750\nM:102:103:750\n'):
                database.write_text(data)
                with self.assertRaises(ValueError):
                    package_ownership(target)


if __name__ == '__main__':
    unittest.main()
