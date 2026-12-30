"""Run provisional actual-kernel cases, keeping their verdicts separate."""
import argparse
import hashlib
import json
import os
import signal
from pathlib import Path
import subprocess
import sys

from confirmed import identity, WORK


def run_case(fork,root,ident,rows,name,script,argv,receipts,diagnostic=False,timeout=180):
    row={'case':name,'status':'provisional','verdict':'FAIL',**ident,'evidence':{},'individual_receipts':[]}
    try:
        with subprocess.Popen([sys.executable,str(fork/script),*map(str,argv)],start_new_session=True) as proc:
            try:
                row['process_exit']=proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid,signal.SIGKILL)
                proc.wait()
                raise
        for file in receipts:
            result=json.loads(file.read_text())
            if result['image_sha256']!=ident['image_sha256'] or (diagnostic and
                    result['diagnostic_rootfs_sha256']!=ident['diagnostic_rootfs_sha256']):
                raise ValueError('wrong candidate artifact')
            row['evidence'][str(file.relative_to(root))]=hashlib.sha256(file.read_bytes()).hexdigest()
            if 'fixture_id' in result:
                row['individual_receipts'].append({k:result[k] for k in ('fixture_id','model','expected','actual') if k in result})
        if row['process_exit']==0 and len(row['evidence'])==len(receipts):
            row['verdict']='PASS (modeled only)'
    except (OSError,ValueError,KeyError,subprocess.TimeoutExpired) as exc:
        row['error']=str(exc)
    rows.append(row)
    (root/'provisional-receipt.json').write_text(json.dumps({**ident,'cases':rows},indent=2)+'\n')
    print(name,row['verdict'],flush=True)


def reconcile_board_matrix(out,root,ident,rows):
    if (out/'provisional.json').is_file():
        report=json.loads((out/'provisional.json').read_text())
        rows[-1]['individual_results']=report['cases']
        # The canonical matrix is not the owner of AP6212A transport. Preserve
        # its NOT TESTED generic verdict, but report the dedicated actual run.
        ap=next(row for row in rows if row['case']=='ap6212a')
        for case in report['cases']:
            if case['fixture_id']=='f008-ap6212a-transport':
                case['dedicated_validation']=ap['verdict']
                case['modeled_capability_verdict']=ap['verdict']
        for case in report['cases']:
            for subcase in case.get('storage_subcases',[]):
                if subcase['image_sha256']!=ident['image_sha256'] or subcase['diagnostic_rootfs_sha256']!=ident['diagnostic_rootfs_sha256']:
                    rows[-1]['verdict']='FAIL'; rows[-1]['error']='wrong storage artifact'
        if rows[-1]['verdict'].startswith('PASS') and any(c['status']=='NOT TESTED' for c in report['cases']):
            rows[-1]['verdict']='COMPLETED (some capabilities not tested)'
        (root/'provisional-receipt.json').write_text(json.dumps({**ident,'cases':rows},indent=2)+'\n')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--image',type=Path,required=True); p.add_argument('--rootfs',type=Path,required=True)
    p.add_argument('--version',required=True); p.add_argument('--work',type=Path,default=WORK)
    args=p.parse_args(); work=args.work.resolve(); image=args.image.resolve(); rootfs=args.rootfs.resolve()
    ident=identity(image,rootfs,work/'fork-revision.txt')
    fork=work/'fork/tools/k2-kernel'; qemu=work/'arm/build-arm/qemu-system-arm'
    root=work/'results/provisional'; root.mkdir(parents=True,exist_ok=False)
    inputs=work/'contract-inputs'; candidate=('--candidate-image',image,'--candidate-rootfs',rootfs,
                                               '--candidate-version',args.version)
    rows=[]

    from functools import partial
    run=partial(run_case,fork,root,ident,rows)

    for model in ('k2-pro','k2'):
        out=root/('nv3049-'+model)
        run('nv3049-'+model,'nv3049-contract.py',(qemu,image,out,'--model',model),[out/'result.json'])
    out=root/'ap6212a'
    run('ap6212a','ap6212a-contract.py',(qemu,inputs/'ap6212a',out,'--fetch',*candidate),
        [out/case/'result.json' for case in ('registered','missing-firmware','wrong-family','association')],True,500)
    out=root/'base-aic'
    run('base-aic8800dc','base-aic-registration-contract.py',(qemu,inputs/'base-aic',out,'--fetch',*candidate),
        [out/'candidate/result.json'],True,500)
    out=root/'d80'
    # D80 and storage share the verified Pro AIC and Base stock input files.
    run('aic8800d80-u02','d80-registration-contract.py',(qemu,inputs/'d80',out,'--fetch','--candidate-only',*candidate),
        [out/('candidate-'+model)/'result.json' for model in ('k2-pro','k2')],True,500)
    out=root/'board-matrix'
    # Canonical provisional runner dispatches strict SPI variants and storage;
    # it records each profile independently, including untested capabilities.
    fetch=() if (inputs/'d80/base-stock.squashfs').is_file() else ('--fetch-storage-inputs',)
    run('provisional-board-matrix','provisional.py',(qemu,image,out,'--jobs',1,'--base-shared-optical',
        '--storage-inputs',inputs/'d80',*fetch,'--storage-candidate-rootfs',rootfs,
        '--storage-candidate-version',args.version),[out/'provisional.json'],timeout=1200)
    reconcile_board_matrix(out,root,ident,rows)
    # This file reports model outcomes; it never participates in the confirmed gate.
    print('Provisional: '+str(sum(r['verdict'].startswith('PASS') for r in rows))+'/'+str(len(rows))+' groups passed')

if __name__=='__main__':
    main()
