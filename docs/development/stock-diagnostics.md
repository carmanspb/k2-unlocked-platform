# Validating boot logging with the stock kernel

Run a stock control before using missing output to diagnose a custom kernel. This guide
shows how to prepare the control tools and test their RAM handoff locally. The control
separates a failed reporting path from a kernel failure; missing logs alone cannot
distinguish them.

The K2 Plus Creality 1.1.8.0 kernel has `CONFIG_BLK_DEV_INITRD` disabled, so it cannot
execute an external diagnostic initramfs. The control keeps that kernel and the
read-only stock root, copies diagnostic tools from a private UDISK folder to RAM, and
enters diagnostic init without normal printer startup.

## Bootstrap sequence

The board-qualified one-time boot handler selects `/bin/sh` as init. Its command mounts
UDISK read-only with journal replay disabled and executes the staged `bootstrap` script.
Normal A selectors and the normal boot command remain unchanged.

`compatibility-check/runtime/diagnostic/stock-bootstrap` mounts a small tmpfs, copies the
diagnostic root and the `finish` script into RAM, and **executes the RAM script before
unmounting UDISK**. Executing a script directly from UDISK keeps that mount busy; trying
to unmount it from the same script can terminate PID 1 before logging starts.

`compatibility-check/runtime/diagnostic/stock-finish` unmounts the source filesystem and
enters the RAM diagnostic root. Diagnostic init reports `kernel-release-<release>`
before configuring USB and probing persistent storage. The release comes from `uname
-r`, so it remains available even when the kernel's small ring buffer has overwritten
its initial version banner. No hostname is included in this report.

USB snapshots work without writable persistent storage. If UDISK needs journal recovery,
the persistent logger refuses writes and reports the refusal over USB. Filesystem repair
belongs to a separate recovery procedure; performing it here would change the storage
being used as a diagnostic baseline.

## Prepare the local tools

Build the static userspace as described in the [diagnostic image
guide](diagnostic-image.md), then create a fresh local bootstrap package:

```sh
python3 compatibility-check/build/prepare-stock-bootstrap.py \
  --userspace work/diagnostic/userspace/artifacts \
  --output work/diagnostic/stock-bootstrap-package
```

The package contains `diagnostic-root.tar`, both bootstrap scripts and software
checksums. It contains no stock kernel or stock rootfs. The script checks static ARM
executables and archive hashes and refuses stale diagnostic userspace. It does not
connect to a printer or install anything.

The staging directory is `/mnt/UDISK/k2-unlocked-stock-control`. It must be newly
created, private and verified before use; existing contents must not be overwritten.
Remove only the verified files staged for the control after recovering to stock.

## Offline regression

The VM test uses the actual stock BusyBox and its libraries with a **modern VM kernel**.
It does not boot Creality's kernel in an emulator or emulate K2 hardware. It tests the
stock shell, filesystem bootstrap, RAM handoff and diagnostic logging on disposable
files.

Prepare a private stock-userspace cache with `bin/busybox` and these files under `lib/`:
`ld-linux-armhf.so.3`, `librt.so.1`, `libpthread.so.0`, `libcrypt.so.1`, `libm.so.6`,
`libresolv.so.2` and `libc.so.6`. Its `manifest.json` maps each relative filename to its
SHA-256. Take these software files from the same stock root; no printer identity,
account files or configuration are needed.

```sh
python3 compatibility-check/build/smoke-stock-bootstrap.py \
  --stock-userspace work/stock/userspace \
  --bootstrap work/diagnostic/stock-bootstrap-package \
  --image work/diagnostic/image \
  --output work/diagnostic/stock-bootstrap-positive
```

The test verifies startup and kernel identity, kills the VM abruptly, recovers logs from
its disposable disk and checks that the read-only root fixture did not change. Repeat
with `--case held-script` and a new output directory to reproduce the busy-source-mount
failure and require the expected panic. Neither case attaches a host device, connects to
the printer or provides guest networking.

## Hardware acceptance

Use the established one-time selector, bounded receive-only USB capture and scheduled
power-cycle recovery. A stock control may read the original A kernel without modifying
it. Custom candidates remain confined to backed-up B, with verified image/read-back and
restoration afterward. Never write stock A or change normal A selectors.

A passing control requires USB evidence of the expected kernel release, diagnostic init
entry, completed startup and kernel messages. Record whether persistent logging
succeeded or refused storage. Then verify return to normal stock A, cleared one-time
state, both original kernel hashes, the complete original boot environment and
restoration of the original USB connection. No motion, heating or printer-application
tests are part of this control.

Retain raw evidence privately. See the [USB capture
details](diagnostic-image.md#choosing-a-log-collection-path) for framing and bounds.
Some Linux generic USB serial drivers expose `new_id` without `remove_id`; on a
dedicated capture host, an unused module loaded solely for the test can be unloaded
after the diagnostic device disappears. Do not unload a pre-existing or in-use serial
driver.
