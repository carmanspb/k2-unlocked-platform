# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Boundaries for the dependency-only wheelhouse."""
import hashlib
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('runtime_python', ROOT / 'platform/build/support/runtime_python.py')
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RuntimePython(unittest.TestCase):
    def test_source_wheel_selection_excludes_incompatible_abis_and_duplicates(self):
        item = {'name': 'dbus-fast', 'version': '5.0.22', 'type': 'sdist'}
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / 'dbus_fast-5.0.22-cp314-cp314-manylinux_armv7l.whl').touch()
            (folder / 'dbus_fast-5.0.22-cp313-cp313-musllinux_1_2_armv7l.whl').touch()
            with self.assertRaises(ValueError):
                runtime.choose_wheel(item, folder, digest)
            correct = folder / 'dbus_fast-5.0.22-cp314-cp314-musllinux_1_2_armv7l.whl'
            correct.touch()
            self.assertEqual(runtime.choose_wheel(item, folder, digest), correct)
            (folder / 'dbus_fast-5.0.22-py3-none-any.whl').touch()
            with self.assertRaises(ValueError):
                runtime.choose_wheel(item, folder, digest)

    def test_upstream_wheel_requires_exact_hash_and_regular_file(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            wheel = folder / 'serial-1-py3-none-any.whl'
            wheel.write_bytes(b'pinned bytes')
            item = {'type': 'bdist_wheel', 'filename': wheel.name, 'sha256': digest(wheel)}
            self.assertEqual(runtime.choose_wheel(item, folder, digest), wheel)
            other = folder / 'other'
            wheel.rename(other)
            wheel.symlink_to(other)
            with self.assertRaises(ValueError):
                runtime.choose_wheel(item, folder, digest)
            wheel.unlink()
            wheel.write_bytes(b'modified bytes')
            with self.assertRaises(ValueError):
                runtime.choose_wheel(item, folder, digest)
