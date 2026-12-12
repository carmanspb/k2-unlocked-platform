"""Exercise the Developer Boot package entry point and provenance handoff."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('developer_package', ROOT / 'platform/build/build-developer-boot.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class DeveloperPackage(unittest.TestCase):
    def test_build_keeps_verified_platform_manifest_for_output_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            kernel = base / 'kernel'
            kernel.mkdir()
            files = {'modules.tar': b'modules', 'kernel.config': b'CONFIG_KEXEC=y\n'}
            for name, data in files.items():
                (kernel / name).write_bytes(data)
            record = {'files': {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
                      'initramfs_sha256': None}
            (kernel / 'manifest.json').write_text(json.dumps(record))
            platform = {'artifacts': {'rootfs.tar': {'sha256': 'verified-platform-digest'}}}
            packer = {'read_shared_kernel': lambda _: ('kernel.img', b'boot', 'digest', 'release')}
            with (patch.object(builder, 'release_version', return_value='0.2.0'),
                  patch.object(builder, 'artifact_root', return_value=base / 'artifacts'),
                  patch.object(builder, 'read_rootfs', return_value=(base / 'rootfs.tar', platform)),
                  patch.object(builder, 'service_digest', return_value='services-digest'),
                  patch.object(builder.runpy, 'run_path', return_value=packer),
                  patch.object(builder, 'build_trial_archive', return_value='manifest-digest') as build_archive):
                builder.build(kernel, base / 'services.tar.gz', startup_report=True)
            self.assertIs(build_archive.call_args.args[-1], platform)
            self.assertTrue(build_archive.call_args.args[5])
