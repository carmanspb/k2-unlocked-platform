# Checking watchdog handoff and restart

Use these checks when changing watchdog initialization or the kernel's restart path.
They separate three questions: whether the driver registers, how it handles a watchdog
inherited from the bootloader, and whether the printer actually resets. Only the last
question requires physical return evidence.

The diagnostic profile exposes read-only Sunxi watchdog status. Assembly checks its
register range, compatible strings, clock, reset, interrupt and timeout. Reading status
does not open or arm the watchdog.

## Boot watchdog handoff

The LTS driver leaves a stopped watchdog stopped. If the bootloader already started it,
the driver reads its interval and registers it as running instead of unconditionally
stopping it. Reserved interval encodings use the driver fallback; the half-second
interval is rounded up to the supported minimum.

Builds pin `CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y` and `CONFIG_WATCHDOG_OPEN_TIMEOUT=0`.
The kernel services an inherited watchdog without requiring userspace to open it before
a deadline. This is separate from the compatibility trial's independent return timer and
does not establish that a physical reset will work.

## Restart-handler ordering

Linux 6.18.66 registers PSCI reset at priority 129 and the Sunxi watchdog at 128. The
Plus diagnostic option `build-kernel.py --watchdog-first-restart-probe` selects priority
255 so the watchdog runs first. It preserves PSCI CPU bring-up, normal shutdown, reset
registers and timeout programming. Standard and other-model builds retain their
defaults.

The assembler requires normal no-USB kernel-test mode and rejects mixed reset methods.
Qualify return separately for each board and profile using the [hardware acceptance
criteria](kernel-validation.md#acceptance-criteria). An option selected for a diagnostic
build does not qualify production firmware or loaded operation.

## Software checks

Run the matching compiled-candidate ordering and shutdown checks with Unicorn and ARM
GNU binutils:

```sh
python3 tools/kernel-test/host/audit-watchdog-boot.py --help
python3 tools/kernel-test/host/audit-restart-priority.py --help
python3 tools/kernel-test/host/audit-shutdown-path.py --help
```

Use the command's required candidate paths and output file. The boot audit requires the
patched source directory, matching ELF and a fresh output file; it checks 32
running/stopped interval cases against pinned source/layout assumptions. The checks
model external services and verify takeover, dispatch and priority selection. They do
not execute real clock, reset or peripheral operations. A pre-reboot marker records
intent, not proof that a particular handler ran.

## Development-only reset controls

Emergency restart, stock-wait and watchdog-expiry controls are explicit, mutually
restricted development options. They are excluded from the normal compatibility
workflow. Emergency restart bypasses normal shutdown stages; expiry arms the watchdog
while Linux continues running. Neither is a production restart policy.

Retain the same inactive-slot backup, original normal boot selection, bounded logs and
[power-cycle fallback](../recovery/kernel-test.md) for any qualified trial. Report
automatic return separately from device checks. Missing evidence remains inconclusive.
