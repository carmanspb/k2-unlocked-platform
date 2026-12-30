"""Run and bind reviewed hardware contracts to the exact candidate artifacts."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = Path('work/ci/scribbler').resolve()
# Explicit reviewed inventory; never infer required cases from discovered results.
PANEL = 'f012-c10-tjc-goodix-stock1183'
PLUS = 'f008-c13-gc9503-goodix'
USB = 'f008-c13-chamber-usb-bulk'
AIC = 'f012-c10-aic8800dc-sdio'
AP = 'f008-ap6256-owner'
STORAGE = 'f008-dv4032-udisk'
CAMERAS = ('f008-c13-chamber-h264-1080p15', 'f008-c13-spidc-chamber-capture',
           'f012-c10-chamber-h264-720p15', 'f021-c10-chamber-h264-720p15')
REQUIRED = (PANEL, PLUS, USB, AIC, AP, STORAGE, *CAMERAS)
DIAGNOSTIC = {AIC, AP, STORAGE}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text())


def require(value, message):
    if not value:
        raise ValueError(message)


def identity(image, rootfs, revision):
    image_sha, rootfs_sha = digest(image), digest(rootfs)
    manifest = read(rootfs.parent/'manifest.json')
    require(manifest['kernel_sha256'] == image_sha and
            manifest['files']['rootfs.squashfs'] == rootfs_sha,
            'diagnostic rootfs does not belong to exact kernel image')
    sha = revision.read_text().strip()
    require(re.fullmatch('[a-f0-9]{40}', sha), 'invalid Scribbler revision')
    return {'image_sha256':image_sha, 'diagnostic_rootfs_sha256':rootfs_sha,
            'scribbler_revision':sha}


def bound(path, ident, diagnostic=False):
    row = read(path)
    require(row['image_sha256'] == ident['image_sha256'], 'wrong kernel: '+str(path))
    if diagnostic:
        require(row['diagnostic_rootfs_sha256'] == ident['diagnostic_rootfs_sha256'],
                'wrong diagnostic rootfs: '+str(path))
    return row


def evidence(name, ident, paths, diagnostic=False):
    return {'fixture_id':name, 'status':'confirmed', 'verdict':'PASS',
            'image_sha256':ident['image_sha256'],
            'diagnostic_rootfs_sha256':ident['diagnostic_rootfs_sha256'] if diagnostic else None,
            'scribbler_revision':ident['scribbler_revision'],
            'evidence':{str(Path(path.parent.name)/path.name):digest(path) for path in paths}}


def validate_receipt(receipt, ident):
    require(all(receipt[k] == v for k,v in ident.items()), 'aggregate artifact identity differs')
    rows = receipt['confirmed']
    require(isinstance(rows,list) and len(rows)==len(REQUIRED) and
            {r['fixture_id'] for r in rows}==set(REQUIRED), 'missing or duplicate confirmed fixture')
    for row in rows:
        name=row['fixture_id']
        require(row['status']=='confirmed' and row['verdict']=='PASS' and
                row['image_sha256']==ident['image_sha256'] and
                row['scribbler_revision']==ident['scribbler_revision'] and
                row['diagnostic_rootfs_sha256']==(ident['diagnostic_rootfs_sha256'] if name in DIAGNOSTIC else None)
                and row['evidence'] and all(re.fullmatch('[a-f0-9]{64}',h) for h in row['evidence'].values()),
                'invalid or skipped confirmed receipt: '+name)


def optical(root, ident, name, model):
    p=root/'result.json'; row=bound(p, ident)
    targets=row['targets']
    expected=[[60,60],[419,60],[240,400],[60,739],[419,739]]
    require(row['visible_targets']==row['goodix_events']==5 and row['panel_states']==['ready'] and
            row['boot_model']==[model] and row['panel_driver_enabled'] is True and not row['kernel_errors'] and
            [t['xy'] for t in targets]==expected and all(t['visible'] is True and
            t['goodix_event'] is True and t['panel_state']=='ready' and t['pixel'][1]>20 and
            t['pixel'][1]>2*max(t['pixel'][0],t['pixel'][2]) and max(t['outside'])<10 for t in targets),
            'incomplete optical/touch evidence: '+name)
    return evidence(name,ident,[p])


def collect_storage(root,ident):
    paths=[]
    for case,status,reason in [('clean','mounted-read-only',None),
                               ('duplicate-label','read-only-mount-failed','partition-missing-or-ambiguous'),
                               ('bad-ext4','read-only-mount-failed','mount-failed')]:
        p=root/f'confirmed/storage/{case}/result.json'; row=bound(p,ident,True)
        require(row['case']==case and row['udisk']==status and row['udisk_probe_reason']==reason and
                row['evidence_crc_verified'] is True and row['read_only_ranges_unchanged'] is True and
                row['before']==row['after'] and len(row['actual_geometry']['partitions'])==14,
                'storage contract failed: '+case)
        paths.append(p)
    return evidence(STORAGE,ident,paths,True)


def collect_cameras(root,ident):
    rows=[]
    p=root/'confirmed/chamber.json'; row=bound(p,ident)
    require(len(row['cases'])==len(CAMERAS) and {r['fixture_id'] for r in row['cases']}==set(CAMERAS),
            'missing or duplicate chamber camera result')
    for case in row['cases']:
        require(case['image_sha256']==ident['image_sha256'] and case['status'] in ('PASS','WARN') and
                case['clean_frames']==60 and case['errors']==0 and case['sequence_gaps']==0 and
                case['total_frames']==60+int(case['startup_warning']) and
                ((case['status']=='WARN')==case['startup_warning']), 'camera failed: '+case['fixture_id'])
        rows.append(evidence(case['fixture_id'],ident,[p]))
    return rows


def collect(root, ident):
    """Read only fresh, exact-candidate outputs; runner exit status is also mandatory in CI."""
    require(read(root/'confirmed/job-identity.json')==ident, 'confirmed guest job identity differs')
    for folder in ('panel-contract','plus-panel-contract'):
        require((root/folder/'scribbler-revision.txt').read_text().strip()==ident['scribbler_revision'],
                folder+' revision differs')
    require(read(root/'results-chamber.json')['scribbler_revision']==ident['scribbler_revision'],
            'chamber capture job revision differs')
    rows=[optical(root/'panel-contract',ident,PANEL,'Creality K2 Pro'),
          optical(root/'plus-panel-contract',ident,PLUS,'Creality K2 Plus')]
    p=root/'confirmed/usb/result.json'; row=bound(p,ident)
    require(not row['policy_errors'] and not row['transport_errors'] and row['responses']==120 and
            row['capture']['clean']==180 and row['capture']['sequence_gaps']==0 and
            row['registers']['chamber']['itc']==64 and row['registers']['regular']['itc']==1,
            'USB policy or concurrent capture failed')
    rows.append(evidence(USB,ident,[p]))
    p=root/'confirmed/aic/candidate/result.json'; row=bound(p,ident,True)
    require(row['expected']==row['actual']=='registered-down' and row['model']=='k2-pro' and
            row['fresh_record_crc_verified'] is True and row['root_filesystems_unchanged'] is True,
            'AIC registration failed')
    rows.append(evidence(AIC,ident,[p],True))
    aps=[]
    for case,expect in [('registered','registered-down'),('missing-firmware','firmware-unavailable')]:
        p=root/f'confirmed/ap/{case}/result.json'; row=bound(p,ident,True)
        require(row['expected']==row['actual']==expect and row['model']=='k2-plus' and
                row['fresh_record_crc_verified'] is True and row['root_filesystems_unchanged'] is True,
                'AP6256 registration evidence failed')
        aps.append(p)
    # Association is a synthetic transport control, not an additional physical claim.
    p=root/'confirmed/ap/association/result.json'; row=bound(p,ident,True)
    require(row['association']=='synthetic-open-ap' and row['bidirectional_payload'] is True and
            row['external_network'] is False and row['root_filesystems_unchanged'] is True,
            'AP6256 synthetic link/payload failed')
    aps.append(p); rows.append(evidence(AP,ident,aps,True))
    rows.append(collect_storage(root,ident))
    rows.extend(collect_cameras(root,ident))
    # This transport control shares the concurrent real-guest test but is
    # explicitly provisional: the CDC responder is not physical Cartographer.
    companion=evidence('f008-c13-synthetic-cdc-transport',ident,[root/'confirmed/usb/result.json'])
    companion.update(status='provisional',verdict='PASS (synthetic only)')
    result={**ident,'confirmed':rows,'provisional_companion':[companion]}
    validate_receipt(result,ident)
    return result


def invoke(fork, name, *args):
    subprocess.run([sys.executable,str(fork/'tools/k2-kernel'/name),*map(str,args)],check=True)


def execute_extra(fork, qemu, image, rootfs, version, root, inputs, ident):
    backends=subprocess.check_output([str(qemu),'-M','creality-t113','-netdev','help'],text=True,stderr=subprocess.STDOUT)
    require('user' in backends.split(), 'Scribbler lacks required restricted user-network backend')
    out=root/'confirmed'; out.mkdir(parents=True,exist_ok=False)
    (out/'job-identity.json').write_text(json.dumps(ident,indent=2)+'\n')
    candidate=('--candidate-image', image, '--candidate-rootfs', rootfs, '--candidate-version', version)
    invoke(fork,'usb-contract.py',qemu,image,out/'usb')
    def fetch(name):
        return () if (inputs/name/'stock.squashfs').is_file() else ('--fetch',)
    invoke(fork,'aic-registration-contract.py',qemu,inputs/'aic',out/'aic',*fetch('aic'),'--candidate-only',*candidate)
    invoke(fork,'ap6256-contract.py',qemu,inputs/'ap',out/'ap',*fetch('ap'),*candidate)
    storage_fetch=(*fetch('storage'),'--reuse-stock',inputs/'ap/stock.squashfs') if fetch('storage') else ()
    invoke(fork,'storage-contract.py',qemu,inputs/'storage',out/'storage',*storage_fetch,*candidate)


def chamber(fork,image,root):
    invoke(fork,'chamber-capture-contract.py','--matrix',HERE/'matrix.py','--results',
           root/'results-chamber.json','--logs',root,'--image',image,'--output',root/'confirmed/chamber.json')


def packaged_pair(release):
    """Verify the production boot image and diagnostic ZIP contain the same exact pair."""
    files=read(release/'distribution-assets.json')['files']
    for name in ('kernel-bundle.tar','rootfs.tar','platform-tools.tar'):
        require(digest(release/name)==files[name],'release file checksum differs: '+name)
    archive=release/'kernel-test.zip'
    require(digest(archive)==(release/'kernel-test.zip.sha256').read_text().split()[0],
            'compatibility zip checksum differs')
    with tarfile.open(release/'kernel-bundle.tar') as tar, zipfile.ZipFile(archive) as bundle:
        manifest=json.load(tar.extractfile('manifest.json'))
        name=manifest['boot_image']
        require(name==Path(name).name and sum(m.name==name for m in tar.getmembers())==1 and
                tar.getmember(name).isfile(), 'invalid packaged boot image')
        image=tar.extractfile(name).read(16*1024*1024+1)
        meta=json.loads(bundle.read('release.json'))
        require(len(image)==16*1024*1024 and name==meta['kernel']['filename'] and
                bundle.namelist().count(name)==1 and bundle.namelist().count('rootfs.squashfs')==1 and
                bundle.read(name)==image, 'packaged compatibility and production kernels differ')
        rootfs=bundle.read('rootfs.squashfs')
    image_sha=hashlib.sha256(image).hexdigest(); rootfs_sha=hashlib.sha256(rootfs).hexdigest()
    require(image_sha==manifest['files'][name]==meta['kernel']['sha256']==meta['files'][name] and
            rootfs_sha==meta['files']['rootfs.squashfs'], 'packaged pair checksum differs')
    return name,image,rootfs,image_sha,rootfs_sha


def materialize_reused(release,destination):
    # Read immutable existing packages only. The temporary manifest is derived
    # from validated embedded ZIP and tar metadata, not a rebuilt filesystem.
    name,image,rootfs,kernel_sha,rootfs_sha=packaged_pair(release)
    destination.mkdir(parents=True,exist_ok=False)
    kernel=destination/name; kernel.write_bytes(image)
    (destination/'rootfs.squashfs').write_bytes(rootfs)
    (destination/'manifest.json').write_text(json.dumps({
        'kernel_sha256':kernel_sha,'files':{'rootfs.squashfs':rootfs_sha}},indent=2)+'\n')
    return kernel


def verify_packaged(release,ident,receipt):
    validate_receipt(receipt,ident)
    _,_,_,kernel,rootfs=packaged_pair(release)
    require(kernel==ident['image_sha256'] and rootfs==ident['diagnostic_rootfs_sha256'],
            'release packages do not contain the qualified candidate pair')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=('extra','all','finalize','verify-packaged','materialize-reused'))
    p.add_argument('--image',type=Path); p.add_argument('--rootfs',type=Path)
    p.add_argument('--version'); p.add_argument('--work',type=Path,default=WORK)
    p.add_argument('--results',type=Path); p.add_argument('--release-dir',type=Path); args=p.parse_args()
    if args.mode=='materialize-reused':
        if args.release_dir is None or args.results is None:
            p.error('--release-dir and --results are required for materialize-reused')
        print(materialize_reused(args.release_dir,args.results))
        return
    if not all((args.image,args.rootfs,args.version)):
        p.error('--image, --rootfs and --version are required')
    work=args.work.resolve(); root=(args.results or work/'results').resolve()
    image=args.image.resolve(); rootfs=args.rootfs.resolve()
    ident=identity(image,rootfs,work/'fork-revision.txt')
    if args.mode=='verify-packaged':
        if args.release_dir is None:
            p.error('--release-dir is required for verify-packaged')
        verify_packaged(args.release_dir,ident,read(root/'confirmed-receipt.json'))
        return
    fork=work/'fork'; qemu=work/'arm/build-arm/qemu-system-arm'
    if args.mode in ('all','extra'):
        execute_extra(fork,qemu,image,rootfs,args.version,root,work/'contract-inputs',ident)
    if args.mode=='all':
        invoke(fork,'panel-contract.py',qemu,image,root/'panel-contract')
        (root/'panel-contract/scribbler-revision.txt').write_text(ident['scribbler_revision']+'\n')
        invoke(fork,'plus-panel-contract.py',qemu,image,root/'plus-panel-contract')
        (root/'plus-panel-contract/scribbler-revision.txt').write_text(ident['scribbler_revision']+'\n')
        subprocess.run([sys.executable,str(HERE/'matrix.py'),str(image),'--group','chamber'],check=True)
    if args.mode in ('all','finalize'):
        chamber(fork,image,root)
        result=collect(root,ident)
        (root/'confirmed-receipt.json').write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps(result,indent=2))

if __name__=='__main__':
    main()
