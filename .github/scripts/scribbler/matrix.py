"""Boot the selected shared image and exercise V4L2 on both T113 controllers."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time

WORK = Path('work/ci/scribbler').resolve()
QEMU = WORK / 'arm/build-arm/qemu-system-arm'
LOGS = WORK / 'results'
HOSTS = {'chamber': ('4101000', 0), 'secondary': ('4200000', 2)}
MODES = ('bulk', 'iso')
STARTUP = 'only frame 0 flagged'


def feed(sock):
    """Give Scribbler a constant YUYV frame to encode as H.264."""
    try:
        with sock.accept()[0] as conn, conn.makefile('rb') as requests:
            sent = False
            for line in requests:
                if not line.startswith(b'want'):
                    continue
                if sent:
                    conn.sendall(b'same\n')
                    continue
                w, h = map(int, line.split()[-2:])
                data = b'\x80' * (w * h * 2)
                conn.sendall(b'frame %d\n' % len(data) + data)
                sent = True
    except OSError:
        # QEMU closes the socket when the probe ends.
        return


def stream_command(root, panel, pro, mode, bus, handoff, base=False):
    args = root / 'args'
    args.write_bytes(handoff(panel))
    if pro:
        cmdline = subprocess.check_output(['fdtget', args, '/chosen', 'bootargs'], text=True)
        model = ' k2_compat_model=k2' if base else ''
        subprocess.run(['fdtput', '-t', 's', args, '/chosen', 'bootargs',
                        cmdline.strip() + ' K2_CAPTURE_720P=1' + model], check=True)
    init = WORK / 'capture.cpio'
    for name, offset in [('start', 0), ('end', init.stat().st_size)]:
        subprocess.run(['fdtput', '-t', 'x', args, '/chosen', 'linux,initrd-' + name,
                        hex(0x49000000 + offset)], check=True)
    screen = 'dsi' if pro else 'rgb'
    machine = f'creality-t113,screen=480x800,wifi=none,backlight=5:PF0:low,panel={screen}'
    cmd = [QEMU, '-M', machine, '-nodefaults', '-serial', 'stdio', '-nic', 'none',
           '-display', 'none', '-no-reboot', '-chardev', 'socket,id=c,path=cam',
           '-device', f'scribbler-uvc,bus=usb-bus.{bus},id=primary,chardev=c,h264=on,transfer={mode}']
    # Drive periodic USB scheduling from guest instructions. Host preemption
    # during first-frame encoding can otherwise advance the virtual EHCI clock.
    if mode == 'iso':
        cmd.extend(['-icount', 'shift=3,sleep=off'])
    for file, address in [('z', '0x44000000'), ('args', '0x40000100'),
                          (init, '0x49000000'), ('stub', '0x4b000000,cpu-num=0')]:
        cmd += ['-device', f'loader,file={file},addr={address},force-raw=on']
    return cmd


def wait_for_capture(proc, serial):
    deadline = time.monotonic() + 30
    try:
        while time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.25)
            if re.search(rb'PROBE frames=\d+ errors=\d+\r?\n', serial.read_bytes()):
                break
    finally:
        exited = proc.poll() is not None
        if not exited:
            proc.kill()
    return exited


def capture(root, cmd):
    serial = root / 'serial'
    with socket.socket(socket.AF_UNIX) as sock, serial.open('wb') as out:
        sock.bind(str(root / 'cam'))
        sock.listen(1)
        sock.settimeout(30)
        threading.Thread(target=feed, args=(sock,), daemon=True).start()
        with subprocess.Popen(cmd, cwd=root, stdin=subprocess.DEVNULL,
                              stdout=out, stderr=subprocess.STDOUT) as proc:
            exited = wait_for_capture(proc, serial)
    return serial.read_text(errors='replace'), exited


def stream_errors(log, host, mode, pro):
    errors = [item for item in ('Kernel panic', 'Oops:', 'Internal error:', 'BUG:') if item in log]
    for address, microframes, usec in (('4101000', 64, 8000), ('4200000', 1, 125)):
        if f'ehci-platform {address}.usb: IRQ threshold {microframes} microframes ({usec} us)' not in log:
            errors.append(f'wrong IRQ threshold at {address}')
    mmio, _ = HOSTS[host]
    bus = re.search(rf'ehci-platform {mmio}\.usb: new USB bus registered, assigned bus number (\d+)', log)
    if not bus or f'uvcvideo {bus[1]}-1:1.0: Found UVC ' not in log:
        errors.append('wrong UVC controller')
    size = '1280x720' if pro else '1920x1080'
    if f'H264 {size} 1/15' not in log:
        errors.append('H.264 format or frame interval')
    marker = 'K2 chamber bulk capture: IRQ every 5 buffers, 8 ms scan' if mode == 'bulk' else (
        'K2 chamber capture: 64 packets per URB')
    if host == 'chamber' and marker not in log:
        errors.append('missing chamber batching')
    if host == 'secondary' and 'K2 chamber' in log:
        errors.append('batching on secondary controller')
    frames = re.findall(r'flag frame=(\d+) ', log)
    totals = re.findall(r'PROBE frames=60 errors=(\d+)', log)
    if frames == ['0'] and totals == ['1']:
        errors.append(STARTUP)
    elif frames or totals != ['0']:
        errors.append('incomplete or corrupt capture')
    return errors


def base_boot_errors(log, panel):
    errors = []
    # K2 is also a prefix of both other model names.
    if re.findall(r'Machine model: ([^\r\n]+)', log) != ['Creality K2']:
        errors.append('wrong base K2 device tree')
    if set(re.findall(r'k2-panel-enabled=(\S+)', log)) != {panel}:
        errors.append('panel enable')
    for item in ('fb0: sun4i-drmdrmfb', 'input: Goodix Capacitive TouchScreen',
                 '4101000.usb: EHCI Host Controller', '4200000.usb: EHCI Host Controller'):
        if item not in log:
            errors.append(item)
    return errors


def trial(check, panel, mode, host, base, path):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ('stub', 'z'):
            (root / name).symlink_to(WORK / name)
        if host == 'boot':
            log, errors = check.probe(QEMU, root, panel, 15, None if mode == 'plain' else mode)
        else:
            pro = panel in check.PRO
            cmd = stream_command(root, panel, pro, mode, HOSTS[host][1], check.handoff, base)
            log, exited = capture(root, cmd)
            errors = stream_errors(log, host, mode, pro)
            if base:
                errors.extend(base_boot_errors(log, panel))
            if exited:
                errors.append('unexpected emulator exit')
        path.write_text(log)
        return errors


def run_case(check, panel, mode, host, base=False):
    model = 'K2' if base else 'Pro' if panel in check.PRO else 'Plus'
    name = f'{model}-{panel}-{host}-{mode}'
    retried = False
    try:
        errors = trial(check, panel, mode, host, base, LOGS / (name + '.log'))
        if errors == [STARTUP]:
            retried = True
            errors = trial(check, panel, mode, host, base, LOGS / (name + '-retry.log'))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        errors = [str(exc)]
    status = 'FAIL' if errors else 'WARN' if retried else 'PASS'
    print(name, status, *errors, flush=True)
    return dict(model=model, panel=panel, host=host,
                mode=mode, status=status, retried=retried, errors=errors)


def report(rows, digest):
    summary = ['## Scribbler ARM emulation', f'Image SHA-256 `{digest}`', '',
               '| Probe | K2 Plus | K2 Pro | K2 |', '|---|---|---|---|']
    for host, mode in dict.fromkeys((row['host'], row['mode']) for row in rows):
        cells = [f'{host.title()} {mode}']
        for model in ('Plus', 'Pro', 'K2'):
            results = [r['status'] for r in rows if (r['host'], r['mode'], r['model']) == (host, mode, model)]
            if not results:
                cells.append('—')
                continue
            icon = '🔴' if 'FAIL' in results else '🟡' if 'WARN' in results else '🟢'
            cells.append(f"{icon} {results.count('PASS')}/{len(results)}")
        summary.append('| ' + ' | '.join(cells) + ' |')
    summary += ['', 'Counts show clean first attempts. Yellow indicates a frame-zero error followed '
                'by a clean retry. Red indicates a failure.', '',
                'Boot checks cover panel selection, framebuffer and Goodix registration. Bulk and iso '
                'boots also check UARTs, UVC binding and Pro SDIO enumeration. The capture runs include '
                'base K2 boot checks on both DSI panels. Each stream checks '
                '60 synthetic H.264 frames and driver logs for batching, without measuring IRQ rates.', '']
    for row in rows:
        if row['status'] != 'PASS':
            note = ', '.join(row['errors']) or STARTUP
            retry = ' (retried)' if row['retried'] else ''
            summary.append(f"- {row['status']} {row['model']} {row['panel']} {row['host']} {row['mode']} — {note}{retry}")
    return '\n'.join(summary) + '\n'


def merge(root):
    rows = []
    digest = panels = None
    for host in ('boot', *HOSTS):
        shard = json.loads((root / f'results-{host}.json').read_text())
        if not shard['sha256'] or (digest and digest != shard['sha256']):
            raise ValueError('Mismatched kernel images')
        digest = shard['sha256']
        cases = shard['cases']
        if panels is None:
            panels = {(r['model'], r['panel']) for r in cases}
        modes = ('plain', *MODES) if host == 'boot' else MODES
        expected = {(m, p, host, mode) for m, p in panels for mode in modes}
        if host in HOSTS:
            expected.update(('K2', p, host, mode) for m, p in panels if m == 'Pro' for mode in modes)
        actual = {(r['model'], r['panel'], r['host'], r['mode']) for r in cases}
        if not panels or actual != expected or len(cases) != len(expected):
            raise ValueError(f'Incomplete or duplicate {host} results')
        rows.extend(cases)
    (root / 'results.json').write_text(json.dumps(dict(sha256=digest, cases=rows), indent=2))
    (root / 'summary.md').write_text(report(rows, digest))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('--group', choices=('boot', *HOSTS))
    parser.add_argument('--merge', action='store_true')
    args = parser.parse_args()
    if args.merge:
        return merge(args.image)
    suffix = '-' + args.group if args.group else ''
    image = args.image.read_bytes()
    sys.path.insert(0, str(WORK / 'fork/tools/k2-kernel'))
    import check
    LOGS.mkdir(exist_ok=True)
    (WORK / 'z').write_bytes(check.payload(image))
    digest = hashlib.sha256(image).hexdigest()
    cases = [('boot', 'plain')] + [(host, mode) for host in ('boot', *HOSTS) for mode in MODES]
    if args.group:
        cases = [case for case in cases if case[0] == args.group]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run_case, check, panel, mode, host)
                   for host, mode in cases for panel in check.PLUS + check.PRO]
        # These boards share both DSI panels. Select F021 explicitly in the handoff.
        futures.extend(pool.submit(run_case, check, panel, mode, host, True)
                       for host, mode in cases if host in HOSTS for panel in check.PRO)
        rows = [future.result() for future in futures]
    (LOGS / f'results{suffix}.json').write_text(json.dumps(dict(sha256=digest, cases=rows), indent=2))
    summary = report(rows, digest)
    (LOGS / f'summary{suffix}.md').write_text(summary)
    if 'GITHUB_STEP_SUMMARY' in os.environ:
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as output:
            output.write(summary)
    return int(any(row['status'] == 'FAIL' for row in rows))


if __name__ == '__main__':
    raise SystemExit(main())
