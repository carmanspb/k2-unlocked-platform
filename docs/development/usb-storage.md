# Validate USB storage and fresh-image time zones

Use this procedure to qualify the assembled Alpine image, K2 System, and
selected kernel together. Source inspection or successful device enumeration
alone does not establish that USB browsing, importing, or formatting works.

## Required image contents

- The base package lock includes `dosfstools`, `blkid`, mount utilities, and `tzdata`.
- The kernel includes USB mass storage and the FAT/exFAT filesystem drivers.
- `/mnt/exUDISK` is the managed mount point.
- The selected K2 System build mounts eligible storage at startup and on kernel
  block-device events. Update the services artifact pin to that reviewed build;
  an older pinned binary does not gain this behavior from a Platform source change.
- Touchscreen USB and time-zone actions must use the K2 System API. Stock
  `uci`/`timezone.sh` calls and direct formatting commands are not an Alpine
  integration. Verify the selected touchscreen build before the end-to-end run.
- `/etc/timezone` starts as `Etc/UTC`, with `/etc/localtime` pointing to the
  matching installed zone data. The installed root has a writable overlay.

K2 System mounts only a verified removable USB disk's FAT or exFAT filesystem.
It refuses ambiguous devices or volumes, unmanaged mounts, and nonempty local
mount directories. It does not automatically format a drive. Mounts use
`nodev,nosuid,noexec` and expose files for application reads while keeping writes
with the root service. Non-USB eMMC and controller devices are outside discovery.

## Check the fresh image

1. Boot a fresh assembled image with the selected service build. Confirm that
   K2 System is running.
2. Request `timezone.get` through the local API:

   ```sh
   python3 - <<'PY'
   import socket
   with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
       client.connect('/run/k2-unlocked/system.sock')
       client.sendall(b'{"version":1,"method":"timezone.get"}\n')
       print(client.recv(4096).decode())
   PY
   ```

   Confirm the result contains `"zone":"Etc/UTC"` before changing the zone.
   Change it through the touchscreen, reboot, and confirm that the selection
   remains in this installed slot.
3. Insert a spare FAT32 USB drive. Confirm the exact mount point and flags:

   ```sh
   findmnt -M /mnt/exUDISK -o TARGET,SOURCE,FSTYPE,OPTIONS
   ```

4. Browse the drive on the touchscreen and import a small test G-code file into
   printer storage. Check the imported file without starting a print.
5. Eject the drive through the touchscreen. Confirm it remains unmounted while
   connected, then unplug and reconnect it. Confirm it mounts again.
6. On a spare drive whose contents can be erased, confirm formatting explicitly.
   Check that the result is FAT32 and that the drive is mounted again afterward.
   Formatting must never occur on insertion or without confirmation.
7. Repeat startup with the drive already connected. Test a partitioned drive,
   a whole-disk FAT volume, and exFAT storage. With multiple eligible drives or
   multiple supported volumes, verify that the service refuses an ambiguous choice.

Record the exact image, K2 System build, kernel release, filesystem layout,
and observed results. Physical mounting, removal, import, and formatting remain
unverified until these checks pass on the printer. Keep support evidence free
of private file names, account information, and printer identifiers.
