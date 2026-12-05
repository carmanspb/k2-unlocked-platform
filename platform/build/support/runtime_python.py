# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Install verified component dependency wheels into target Python environments."""
# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import json
import re
import shutil
import subprocess
import zipfile

ENVIRONMENTS = {
    'klipper': ('cffi', '_cffi_backend', 'greenlet', 'jinja2', 'markupsafe', 'serial',
                'can', 'pkg_resources', 'msgspec', 'numpy', 'scipy', 'typing_extensions'),
    'moonraker': ('tornado.web', 'serial', 'PIL.Image', 'streaming_form_data', 'distro',
                  'inotify_simple', 'libnacl', 'paho.mqtt.client', 'zeroconf',
                  'preprocess_cancellation', 'jinja2', 'dbus_fast', 'apprise',
                  'ldap3', 'periphery', 'importlib_metadata'),
}
PREFIX = '/usr/lib/k2-unlocked/venvs'
PIP_RUNNER = (
    'import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); '
    'runpy.run_module("pip",run_name="__main__")'
)


def wheel_name(name):
    return re.sub(r'[-_.]+', '_', name).lower()


def choose_wheel(item, wheelhouse, digest):
    if item['type'] == 'bdist_wheel':
        filename = item['filename']
        if Path(filename).name != filename:
            raise ValueError('Invalid locked wheel name')
        path = wheelhouse / filename
        if not path.is_file() or path.is_symlink() or digest(path) != item['sha256']:
            raise ValueError('Missing or modified upstream wheel: ' + filename)
        return path
    if item['type'] != 'sdist':
        raise ValueError('Unexpected Python input type')
    prefix = re.escape(wheel_name(item['name']) + '-' + item['version'])
    pattern = re.compile(prefix + r'-(?:py[23](?:\.py[23])?-none-any|cp314-cp314-(?:linux_armv7l|musllinux_[0-9_]+_armv7l))\.whl',
                         re.IGNORECASE)
    options = [path for path in wheelhouse.iterdir()
               if pattern.fullmatch(path.name) and path.is_file() and not path.is_symlink()]
    if len(options) != 1:
        raise ValueError('Expected one built ARMv7 or portable wheel for ' + item['name'])
    return options[0]


def install_environment(name, modules, lock, staging, verified_wheel, run, pip_bootstrap):
    location = PREFIX + '/' + name
    py = location + '/bin/python'
    entries = lock['environments'][name]['inputs']
    wheel_folder = staging / name
    wheel_folder.mkdir()
    hashes = {}
    requirements = []
    for item in entries:
        wheel, source_hash = verified_wheel(item)
        shutil.copyfile(wheel, wheel_folder / wheel.name)
        hashes[wheel.name] = source_hash
        requirements.append('/python-install/' + name + '/' + wheel.name + ' --hash=sha256:' + source_hash)
    requirements_file = name + '.requirements'
    (staging / requirements_file).write_text('\n'.join(requirements) + '\n')
    run(['/usr/bin/python3', '-I', '-B', '-m', 'venv', '--without-pip',
         '--system-site-packages', location])
    pip_command = [py, '-I', '-B', '-u', '-c', PIP_RUNNER, pip_bootstrap, '--isolated',
                   '--disable-pip-version-check', '--no-cache-dir']
    run([*pip_command, 'install', '--no-index', '--no-deps', '--no-compile', '--ignore-installed',
         '--require-hashes', '-r', '/python-install/' + requirements_file])
    run([*pip_command, 'check'])
    versions = dict(lock['environments'][name].get('apk_dependencies', {}),
                    **{item['name']: item['version'] for item in entries})
    probe = (
        'import importlib,importlib.util,importlib.metadata as m; '
        f'assert all(m.version(k) == v for k,v in {versions!r}.items()); '
        f'assert all(importlib.import_module(k) for k in {modules!r}); '
        'assert all(importlib.util.find_spec(k) is None for k in ("pip","klippy","moonraker","cartographer"))'
    )
    run([py, '-I', '-B', '-c', probe])
    return {'path': location, 'wheels': hashes}


def install(lock_path, wheelhouse, staging, command, env, digest):
    lock = json.loads(lock_path.read_text())
    if (lock.get('schema') != 1 or lock.get('arch') != 'armv7' or lock.get('python') != '3.14' or
            set(lock.get('environments', ())) != set(ENVIRONMENTS)):
        raise ValueError('Incompatible runtime Python lock')
    manifest_path = wheelhouse / 'manifest.json'
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise ValueError('Use the wheelhouse produced by build-component-wheels.py')
    manifest = json.loads(manifest_path.read_text())
    toolchain = lock_path.with_name('python-build-apks.lock.json')
    if (manifest.get('schema') != 1 or manifest.get('inputs_sha256') != digest(lock_path) or
            manifest.get('build_apks_sha256') != digest(toolchain)):
        raise ValueError('Wheelhouse provenance differs from the platform locks')

    def verified_wheel(item):
        wheel = choose_wheel(item, wheelhouse, digest)
        source_hash = digest(wheel)
        expected = {'source': item['filename'], 'sha256': source_hash}
        if manifest['wheels'].get(wheel.name) != expected:
            raise ValueError('Wheel differs from its recorded build provenance: ' + wheel.name)
        return wheel, source_hash

    staging.mkdir()
    installer, _ = verified_wheel(lock['installer'])
    with zipfile.ZipFile(installer) as archive:
        archive.extractall(staging / 'pip-bootstrap')
    pip_bootstrap = '/python-install/pip-bootstrap'
    inventory = {}

    def run(argv):
        subprocess.run(command(staging, argv), env=env, check=True, timeout=300)

    for name, modules in ENVIRONMENTS.items():
        inventory[name] = install_environment(name, modules, lock, staging, verified_wheel, run, pip_bootstrap)
    return {'input_lock_sha256': digest(lock_path), 'build_apks_sha256': digest(toolchain),
            'wheelhouse_sha256': digest(manifest_path), 'environments': inventory}
