"""Offline Base normal-boot envelope properties; never touch a printer."""
import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    'base_normal_boot', ROOT / 'platform/diagnostics/prepare-base-normal-boot.py')
boot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(boot)


def tree(properties):
    names, body = bytearray(), bytearray(struct.pack('>I', 1) + bytes(4))
    for name, value in properties.items():
        index = len(names)
        names.extend(name.encode() + b'\0')
        body.extend(struct.pack('>3I', 3, len(value), index))
        body.extend(value + bytes(-len(value) % 4))
    body.extend(struct.pack('>2I', 2, 9))
    start = 56
    strings = start + len(body)
    return (struct.pack('>10I', 0xd00dfeed, strings + len(names), start,
                        strings, 40, 17, 16, 0, len(names), len(body)) +
            bytes(16) + body + names)


def shared_image(*, base_model=b'Creality K2\0', wiring=b'dsi', embedded=True,
                 outer=None, header='k2-unlocked', args='console=ttyS0,115200 rootwait init=/sbin/init'):
    pro = tree({'compatible': b'creality,k2pro\0allwinner,sun8i-t113s\0',
                'model': b'Creality K2 Pro\0', 'fixture-wiring': b'dsi'})
    base = tree({'compatible': b'creality,k2\0allwinner,sun8i-t113s\0',
                 'model': base_model, 'fixture-wiring': wiring})
    props = {'compatible': b'creality,k2plus\0allwinner,sun8i-t113s\0',
             'model': b'Creality K2 Plus\0', 'creality,k2pro-dtb': pro}
    if embedded:
        props['creality,k2-dtb'] = base
    appended = tree(props)
    zimage = bytearray(128)
    struct.pack_into('<III', zimage, 36, 0x016f2818, 0, len(zimage))
    payload = boot.boot_image.append_linux_tree(bytes(zimage), appended)
    return boot.boot_image.android_boot_image(payload, boot.boot_image.pad_bootloader_tree(
        appended if outer is None else outer), header, args)


class NormalBootEnvelope(unittest.TestCase):
    def derive(self, image):
        return boot.base_normal_boot(image, boot.digest(image), 'F021')

    def test_only_bootloader_facing_tree_changes(self):
        image = shared_image()
        payload, appended, outer, name, args = boot.image_parts(image)
        result, receipt = self.derive(image)
        new_payload, new_appended, new_outer, new_name, new_args = boot.image_parts(result)
        self.assertEqual(new_payload, payload)
        self.assertEqual(new_appended, appended)
        self.assertEqual((new_name, new_args), (name, args))
        self.assertEqual(new_outer, boot.boot_image.pad_bootloader_tree(
            boot.properties(appended)['/', 'creality,k2-dtb']))
        self.assertNotEqual(new_outer, outer)
        self.assertEqual(receipt['source_image_sha256'], boot.digest(image))
        self.assertEqual(receipt['derived_image_sha256'], boot.digest(result))
        self.assertEqual(receipt['kernel_payload_sha256'], boot.digest(payload))
        self.assertEqual(self.derive(image), (result, receipt))

    def test_need_explicit_factory_model_and_verified_checksum(self):
        image = shared_image()
        for model in ('F008', 'F012', 'k2', 'F021 F012', '', None):
            with self.subTest(model=model), self.assertRaises(ValueError):
                boot.base_normal_boot(image, boot.digest(image), model)
        with self.assertRaisesRegex(ValueError, 'checksum'):
            boot.base_normal_boot(image, '0' * 64, 'F021')

    def test_rejects_missing_wrong_or_mismatched_base_tree(self):
        for kwargs in (dict(embedded=False), dict(base_model=b'Creality K2 Pro\0'),
                       dict(wiring=b'other'), dict(outer=tree({'compatible': b'other\0'}))):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.derive(shared_image(**kwargs))

    def test_rejects_noncanonical_header_and_trial_arguments(self):
        for kwargs in (dict(header='k2diag-k2'), dict(args='rootwait k2_compat_model=k2')):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.derive(shared_image(**kwargs))
        image = shared_image()
        for offset in (16, 64, 576, 1652, len(image) - 1):
            bad = bytearray(image)
            bad[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                self.derive(bytes(bad))

    def test_derived_image_cannot_be_used_as_canonical_input(self):
        result, _ = self.derive(shared_image())
        with self.assertRaisesRegex(ValueError, 'bootloader-facing tree differs'):
            self.derive(result)

    def test_source_must_be_regular_file(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaisesRegex(ValueError, 'regular offline'):
            boot.read_image(Path(d))

    def test_no_output_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            image = shared_image()
            (path / 'source.img').write_bytes(image)
            existing = path / 'proof.img'
            existing.write_bytes(b'keep')
            from unittest.mock import patch
            with patch('sys.argv', ['prepare-base-normal-boot.py', str(path / 'source.img'),
                       str(existing), '--expected-sha256', boot.digest(image), '--factory-model', 'F021']):
                with self.assertRaises(FileExistsError):
                    boot.main()
            self.assertEqual(existing.read_bytes(), b'keep')


if __name__ == '__main__':
    unittest.main()
