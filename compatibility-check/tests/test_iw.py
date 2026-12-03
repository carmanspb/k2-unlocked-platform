# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Pinned static query-tool provenance and cache safety checks."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import struct
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('iw_builder', ROOT / 'compatibility-check/developer/build-iw.py')
iw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(iw)


def elf(interpreter=False):
    data = bytearray(84)
    data[:7] = b'\x7fELF\x01\x01\x01'
    struct.pack_into('<H', data, 18, 40)
    struct.pack_into('<I', data, 28, 52)
    struct.pack_into('<HH', data, 42, 32, 1)
    struct.pack_into('<I', data, 52, 3 if interpreter else 1)
    return bytes(data)


class QueryArtifact(unittest.TestCase):
    def test_query_ramdisk_requires_private_inputs_and_adds_only_fixed_query_files(self):
        from test_diagnostic import ArchiveFormat
        from test_wireless import prepare, FIRMWARE, NVRAM, MAC
        query = {'binary': elf()}
        with self.assertRaises(ValueError):
            prepare.ramdisk(b'bb', b'logger', query=query)
        bundle = {'firmware': FIRMWARE, 'nvram': NVRAM, 'mac': MAC}
        unpack = ArchiveFormat().unpack
        base = unpack(prepare.ramdisk(b'bb', b'logger', wireless=bundle)[0])
        added = unpack(prepare.ramdisk(b'bb', b'logger', wireless=bundle, query=query)[0])
        self.assertEqual(added.keys() - base.keys(), {
            'bin/iw', 'wireless-regulatory', 'wireless-country.get', 'wireless-clmver.get'})
        self.assertEqual({k: added[k] for k in base}, base)
        self.assertEqual(added['bin/iw'][1], elf())
        self.assertEqual(added['bin/iw'][0][1] & 0o777, 0o755)
        self.assertEqual(added['wireless-regulatory'][0][1] & 0o777, 0o700)
        for name, length in [('country', 12), ('clmver', 512)]:
            header, body = added['wireless-' + name + '.get'][1][:20], added['wireless-' + name + '.get'][1][20:]
            self.assertEqual(struct.unpack('<5I', header), (262, length, 20, 0, 0))
            self.assertEqual(body, name.encode() + b'\0')
            self.assertEqual(added['wireless-' + name + '.get'][0][1] & 0o777, 0o400)
        with self.assertRaises(ValueError):
            prepare.ramdisk(b'bb', b'logger', wireless=bundle, query={'binary': elf(True)})

    def artifact(self, folder, data=None):
        data = elf() if data is None else data
        (folder / 'iw').write_bytes(data)
        manifest = {'schema': 1, 'tool': 'iw', 'version': iw.VERSION,
                    'diagnostic_command': ['phy'], 'archives': iw.ARCHIVES,
                    'libnl_commit': iw.NL_COMMIT, 'linkage': 'static-arm',
                    'build_script_sha256': iw.digest((ROOT / 'compatibility-check/developer/build-iw.py').read_bytes()),
                    'files': {'iw': iw.digest(data)}}
        (folder / 'manifest.json').write_text(json.dumps(manifest))
        return manifest

    def test_only_pinned_static_artifact_with_fixed_query_intent_is_accepted(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            manifest = self.artifact(folder)
            self.assertEqual(iw.load(folder)['binary'], elf())
            for field, value in [('diagnostic_command', ['scan']), ('version', 'other'),
                                 ('archives', {}), ('build_script_sha256', '0' * 64)]:
                with self.subTest(field=field), self.assertRaises(ValueError):
                    (folder / 'manifest.json').write_text(json.dumps(manifest | {field: value}))
                    iw.load(folder)

    def test_dynamic_and_tampered_query_tools_are_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            self.artifact(folder, elf(True))
            with self.assertRaises(ValueError):
                iw.load(folder)
            self.artifact(folder)
            (folder / 'iw').write_bytes(elf() + b'tamper')
            with self.assertRaises(ValueError):
                iw.load(folder)


class QuerySourceCache(unittest.TestCase):
    def archive(self, path, prefix):
        with tarfile.open(path, 'w') as archive:
            data = b'pinned fixture source\n'
            entry = tarfile.TarInfo(prefix + '/fixture.c')
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def test_corrupt_archive_is_refused_before_output_creation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'wrong.tar'
            source.write_bytes(b'wrong')
            output = root / 'build'
            with self.assertRaises(ValueError):
                iw.prepare_sources(SimpleNamespace(iw_archive=source, libnl_archive=source,
                                                   output=output, reuse=False))
            self.assertFalse(output.exists())

    def test_owned_cache_can_be_reused_but_source_changes_are_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            iw_archive, nl_archive = root / 'iw.tar', root / 'nl.tar'
            first = self.archive(iw_archive, 'iw-' + iw.VERSION)
            second = self.archive(nl_archive, 'libnl-tiny-' + iw.NL_COMMIT)
            args = SimpleNamespace(iw_archive=iw_archive, libnl_archive=nl_archive,
                                   output=root / 'build', reuse=False)
            with mock.patch.multiple(iw, IW_SHA256=first, NL_SHA256=second,
                                     ARCHIVES={'iw': first, 'libnl-tiny': second}):
                iw.prepare_sources(args)
                args.reuse = True
                iw.prepare_sources(args)
                file = args.output / ('iw-' + iw.VERSION) / 'fixture.c'
                file.write_text('changed source\n')
                with self.assertRaises(ValueError):
                    iw.prepare_sources(args)
                self.assertEqual(file.read_text(), 'changed source\n')
