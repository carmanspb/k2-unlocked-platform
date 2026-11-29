# Watchdog and restart validation

The diagnostic profile includes the Sunxi watchdog and read-only status attributes. Assembly checks its register range, compatible strings, clock, reset, interrupt and timeout. Status reporting never opens or arms the watchdog; registration is not proof that hardware reset works.

## Restart-handler ordering

Linux 6.18.37 registers PSCI reset at priority 129 and the Sunxi watchdog at 128. The Plus diagnostic option `build-kernel.py --watchdog-first-restart-probe` selects priority 255 so the watchdog runs first. It preserves PSCI CPU bring-up, normal shutdown, reset registers and timeout programming. Standard and other-model builds retain their defaults.

The assembler requires normal no-USB kernel-test mode and rejects mixed reset methods. Qualify return separately for each board and profile using the [hardware acceptance criteria](kernel-validation.md#acceptance-criteria). An option selected for a diagnostic build does not qualify production firmware or loaded operation.

## Software checks

Run the matching compiled-candidate ordering and shutdown checks with Unicorn and ARM GNU binutils:

```sh
python3 tools/kernel-test/host/audit-restart-priority.py --help
python3 tools/kernel-test/host/audit-shutdown-path.py --help
```

Use the command's required candidate paths and output file. The checks model external services and verify dispatch and priority selection. They do not execute real clock, reset or peripheral operations. A pre-reboot marker records intent, not proof that a particular handler ran.

## Development-only reset controls

Emergency restart, stock-wait and watchdog-expiry controls are explicit, mutually restricted development options. They are excluded from the normal compatibility workflow. Emergency restart bypasses normal shutdown stages; expiry arms the watchdog while Linux continues running. Neither is a production restart policy.

Retain the same inactive-slot backup, original normal boot selection, bounded logs and [power-cycle fallback](../recovery/kernel-test.md) for any qualified trial. Report automatic return separately from device checks. Missing evidence remains inconclusive.
