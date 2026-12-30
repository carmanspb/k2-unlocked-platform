"""Fail-closed exact-artifact checks for the confirmed hardware receipt."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import io
import tarfile
import zipfile
import unittest

SCRIPT = Path(__file__).resolve().parents[2]/'.github/scripts/scribbler/confirmed.py'
spec = importlib.util.spec_from_file_location('confirmed', SCRIPT)
confirmed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(confirmed)


class ConfirmedReceipt(unittest.TestCase):
    def test_every_reviewed_case_and_exact_identity_required(self):
        ident=dict(image_sha256='a'*64, diagnostic_rootfs_sha256='b'*64,
                   scribbler_revision='c'*40)
        rows=[dict(fixture_id=name, status='confirmed', verdict='PASS',
                   image_sha256=ident['image_sha256'], scribbler_revision=ident['scribbler_revision'],
                   diagnostic_rootfs_sha256=ident['diagnostic_rootfs_sha256'] if name in confirmed.DIAGNOSTIC else None,
                   evidence={'result.json':'d'*64}) for name in confirmed.REQUIRED]
        valid={**ident,'confirmed':rows}
        confirmed.validate_receipt(valid,ident)
        changes=[lambda r:r['confirmed'].pop(),lambda r:r['confirmed'].__setitem__(0,r['confirmed'][1]),
                 lambda r:r['confirmed'][0].update(verdict='SKIP'),lambda r:r['confirmed'][0].update(status='provisional'),
                 lambda r:r['confirmed'][0].update(image_sha256='e'*64),
                 lambda r:r['confirmed'][0].update(scribbler_revision='e'*40),
                 lambda r:r['confirmed'][3].update(diagnostic_rootfs_sha256='e'*64),
                 lambda r:r['confirmed'][0].update(evidence={}),lambda r:r.update(image_sha256='e'*64)]
        for change in changes:
            receipt=copy.deepcopy(valid); change(receipt)
            with self.subTest(receipt=receipt), self.assertRaises(ValueError):
                confirmed.validate_receipt(receipt,ident)

    def test_manifest_binds_exact_diagnostic_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); image=root/'candidate.img'; rootfs=root/'rootfs.squashfs'; revision=root/'fork-revision.txt'
            image.write_bytes(b'candidate'); rootfs.write_bytes(b'diagnostic'); revision.write_text('a'*40+'\n')
            manifest=root/'manifest.json'; manifest.write_text(json.dumps({
                'kernel_sha256':hashlib.sha256(image.read_bytes()).hexdigest(),
                'files':{'rootfs.squashfs':hashlib.sha256(rootfs.read_bytes()).hexdigest()}}))
            ident=confirmed.identity(image,rootfs,revision)
            self.assertEqual(ident['scribbler_revision'],'a'*40)
            rootfs.write_bytes(b'other candidate')
            with self.assertRaises(ValueError):
                confirmed.identity(image,rootfs,revision)

    def test_packaged_pair_cannot_change_after_qualification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); name='candidate.img'; image=b'ANDROID!'+bytes(16*1024*1024-8)
            rootfs=b'hsqs'+bytes(128)
            h=lambda data: hashlib.sha256(data).hexdigest()
            def write_tar(payload):
                with tarfile.open(root/'kernel-bundle.tar','w') as tar:
                    for path,data in [(name,payload),('manifest.json',json.dumps({
                        'boot_image':name,'files':{name:h(payload)}}).encode())]:
                        item=tarfile.TarInfo(path); item.size=len(data); tar.addfile(item,io.BytesIO(data))
            def write_zip(payload):
                meta={'kernel':{'filename':name,'sha256':h(payload)},'files':{
                    name:h(payload),'rootfs.squashfs':h(rootfs)}}
                with zipfile.ZipFile(root/'kernel-test.zip','w') as bundle:
                    bundle.writestr(name,payload); bundle.writestr('rootfs.squashfs',rootfs)
                    bundle.writestr('release.json',json.dumps(meta))
                (root/'kernel-test.zip.sha256').write_text(confirmed.digest(root/'kernel-test.zip')+'  kernel-test.zip')
            def distribution():
                (root/'distribution-assets.json').write_text(json.dumps({'files':{
                    n:confirmed.digest(root/n) for n in ('kernel-bundle.tar','rootfs.tar','platform-tools.tar')}}))
            for n in ('rootfs.tar','platform-tools.tar'):(root/n).write_bytes(b'fixture')
            write_tar(image); write_zip(image); distribution()
            _,_,_,kernel,diagnostic=confirmed.packaged_pair(root)
            self.assertEqual((kernel,diagnostic),(h(image),h(rootfs)))
            extracted=confirmed.materialize_reused(root,root/'extracted')
            self.assertEqual(confirmed.digest(extracted),h(image))
            revised=image[:-1]+b'x'; write_tar(revised); distribution()
            with self.assertRaises(ValueError):confirmed.packaged_pair(root)

    def test_hardware_source_follows_selected_release_channel(self):
        root=SCRIPT.parents[3]/'.github/workflows'
        shared=(root/'build-artifacts.yml').read_text()
        release=(root/'prepare-release.yml').read_text()
        audit=(root/'kernel-audit.yml').read_text()
        choice="${{ inputs.channel == 'stable' && 'main' || 'develop' }}"
        self.assertIn('source-ref: '+choice,release)
        self.assertIn('ref: '+choice,release)
        self.assertIn('ref: ${{ inputs.source-ref }}',shared)
        self.assertIn('default: develop',shared)
        self.assertIn("github.event_name == 'workflow_dispatch'",audit)
        self.assertNotIn('github.base_ref ==',audit)
