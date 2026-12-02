# Preparing and testing slot logs

Use this guide to mark regular-file images, extract captured records and test write
boundaries on disposable VM disks. You need a matching diagnostic image and the
[reserved-slot format](../architecture/slot-log.md).

These commands run on the development host and accept regular files, not printer
partition paths. Live backups, staging, log collection and restoration are handled by
the installed `kernel-test` workflow.

## Local preparation and recovery

Set `PRIVATE_TRIAL_DIR` to a private directory outside the checkout, with mode `0700`.
Keep raw images, logs and backups there. The commands below operate on regular files
only and never contact a printer.

For an existing verified stock B image whose tail is unused:

```sh
python3 compatibility-check/build/slot-log.py prepare \
  --image "$PRIVATE_TRIAL_DIR/bootB-original.bin" \
  --output "$PRIVATE_TRIAL_DIR/bootB-marked.bin"
```

For a custom diagnostic image, add `--slot-log` when assembling either tree layout. The
assembler adds the marker and header boot flag. With `--device-tree appended`, it also
places the explicit flag in `/chosen/bootargs`, preserving existing arguments, hardware
properties and the reservation map. This is necessary because Linux does not inherit
bootloader edits from a passed tree when it selects an appended tree. The manifest
records the flag source. For appended trees, validate the compiled selection
instructions and run the VM argument regression:

```sh
python3 compatibility-check/build/smoke-appended-handoff.py --image work/diagnostic/image \
  --output work/diagnostic/appended-handoff --qemu qemu-system-arm
```

The VM substitutes a QEMU virt hardware tree, checks startup and retention of the
explicit snapshot flag, and confirms that a conflicting passed-tree marker is ignored.
It does not qualify T113 hardware.

With `--device-tree bootloader`, the trial must separately qualify control-tree
selection; reading the image alone does not select its DTB.

Qualify logging with the [stock-kernel control](stock-diagnostics.md) before relying on
it for a custom trial. Use `kernel-test` for live backups, staging, the qualified
one-time boot and restoration. Keep normal A selectors unchanged and retain the
power-cycle fallback. A stock-only control can mark B's unused tail without changing
either stock kernel payload.

After stock returns, run `./kernel-test --report` from the installed bundle. Reporting
recovers the records before restoration replaces their B-slot storage. To inspect an
already captured regular-file image offline, use:

```sh
python3 compatibility-check/build/slot-log.py extract \
  --image "$PRIVATE_TRIAL_DIR/bootB-after-trial.bin" \
  --output "$PRIVATE_TRIAL_DIR/startup-snapshot.log"
```

The workflow must compare bytes outside the record window, restore the original inactive
payloads and complete environment even if no snapshot is valid, and verify original
hashes, normal A startup, a clear one-time flag, idle state and zero heater targets. The
offline extractor does not install or restore printer payloads.

## Offline validation

Run the unit suite and the ARM smoke test using an unarmed diagnostic image:

```sh
python3 -m unittest discover -s tests -v
python3 compatibility-check/build/smoke-slot-log.py --image work/diagnostic/image \
  --output work/diagnostic/slot-log-valid --case valid
```

Use a fresh output directory for each case. Additional cases are `power-cut`, `unarmed`,
`bad-prefix`, `wrong-label`, `dirty-window`, `oversized`, `missing-flag` and
`read-only`. The script creates its own disposable GPT disk; it accepts no host disk
argument. It verifies that writes stay within the record window, including unchanged
GPT, simulated A/environment partitions, kernel bytes and marker. The power-cut case
uses a separate fault-injected binary that stops after flushing the payload but before
committing its header. That binary is never included in a diagnostic package.

Snapshots can contain printer identifiers and other private kernel output. Keep the
snapshot and VM/printer evidence private; publish only sanitized findings.
