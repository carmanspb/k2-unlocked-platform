"""Best-effort Wi-Fi and authenticated SSH in the firmware RAM root."""
import os
from pathlib import Path
import signal
import subprocess
import time

RUNTIME = Path('/run/k2-unlocked')
NETWORK = '/usr/sbin/k2-network'
QUIET = dict(stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)


def start(log):
    try:
        if Path(NETWORK).is_file():
            return subprocess.Popen(['/usr/bin/python3', '-EBs', __file__], start_new_session=True,
                                    stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    stdout=log.stream or subprocess.DEVNULL)
    except OSError:
        pass
    log.record('Network worker unavailable, continuing offline')
    return None


def stop(worker, log):
    """Close diagnostics only on the successful path, before UDISK unmount."""
    if worker is None:
        return
    try:
        if worker.poll() is None:
            os.killpg(worker.pid, signal.SIGTERM)
            worker.wait(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        log.record('Network worker shutdown incomplete')
    try:
        # Dropbear sessions and wpa_supplicant detach from the startup group.
        subprocess.run(['/bin/busybox', 'killall', 'dropbear', 'wpa_supplicant'], timeout=2, **QUIET)
    except (OSError, subprocess.TimeoutExpired):
        log.record('Network daemon shutdown incomplete')


def record(message):
    # stdout is the append-only upgrade log. Never forward helper output to it.
    try:
        print(f'{time.monotonic():.2f}s Network: {message}', flush=True)
        os.fsync(1)
    except OSError:
        pass


def run(*args, timeout=20):
    subprocess.run(args, check=True, timeout=timeout, **QUIET)


def connect():
    stage = 'terminal'
    try:
        Path('/dev/pts').mkdir(exist_ok=True)
        run('mount', '-t', 'devpts', 'devpts', '/dev/pts')
        stage = 'setup'
        run('ip', 'link', 'set', 'lo', 'up')
        run(NETWORK, '-maintenance', timeout=30)
        stage = 'Wi-Fi'
        profile = RUNTIME / 'wpa_supplicant.conf'
        if not profile.stat().st_size:
            raise OSError
        run('ip', 'link', 'set', 'wlan0', 'up')
        run('wpa_supplicant', '-B', '-i', 'wlan0', '-c', str(profile))
        stage = 'DHCP'
        run('udhcpc', '-i', 'wlan0', '-s', '/bin/firmware-lease', '-t', '12', '-T', '3', '-n', '-q', timeout=45)
        if not (RUNTIME / 'lease-ready').is_file():
            raise OSError
        stage = 'SSH'
        run('/usr/sbin/dropbear', '-j', '-k', '-G', 'root', '-D', '/etc/k2-unlocked/no-authorized-keys',
            '-r', str(RUNTIME / 'ssh/dropbear_ed25519_host_key'))
        record('SSH started')
    except subprocess.CalledProcessError as error:
        record(f'{stage} failed, exit={error.returncode}')
    except subprocess.TimeoutExpired:
        record(f'{stage} timed out')
    except OSError as error:
        record(f'{stage} failed, errno={error.errno}')


if __name__ == '__main__':
    connect()
