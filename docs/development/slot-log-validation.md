# Slot-log preparation and validation

Use the [reserved-slot log contract](../architecture/slot-log.md) for geometry, format and write restrictions. Live installation, extraction and restoration belong to `kernel-test`; the commands below inspect or prepare private regular files on the build host.

## Local preparation and recovery

Set `PRIVATE_TRIAL_DIR` to a private directory outside the checkout, with mode `0700`. Keep raw images, logs and backups there. The commands below operate on regular files only and never contact a printer.

For an existing verified stock B image whose tail is unused:

```sh
python3 tools/kernel-test/host/slot-log.py prepare \
  --image "$PRIVATE_TRIAL_DIR/bootB-original.bin" \
  --output "$PRIVATE_TRIAL_DIR/bootB-marked.bin"
```

For a custom diagnostic image, add `--slot-log` when assembling either tree layout. The assembler adds the marker and header boot flag. With `--device-tree appended`, it also places the explicit flag in `/chosen/bootargs`, preserving existing arguments, hardware properties and the reservation map. This is necessary because Linux does not inherit bootloader edits from a passed tree when it selects an appended tree. The manifest records the flag source. For appended trees, validate the compiled selection instructions and run the VM argument regression:

```sh
python3 tools/kernel-test/host/smoke-appended-handoff.py --image work/diagnostic/image \
  --output work/diagnostic/appended-handoff --qemu qemu-system-arm
```

The VM substitutes a QEMU virt hardware tree, checks startup and retention of the explicit snapshot flag, and confirms that a conflicting passed-tree marker is ignored. It does not qualify T113 hardware.

With `--device-tree bootloader`, the trial must separately qualify control-tree selection; reading the image alone does not select its DTB.

Qualify logging with the [stock-kernel control](stock-diagnostics.md) before relying on it for a custom trial. Use `kernel-test` for live backups, staging, the qualified one-time boot and restoration. Keep normal A selectors unchanged and retain the power-cycle fallback. A stock-only control can mark B's unused tail without changing either stock kernel payload.

After stock returns, run `./kernel-test --report` from the installed bundle. The workflow must recover records before restoring the original B payload. To inspect an already captured regular-file image offline, use:

```sh
python3 tools/kernel-test/host/slot-log.py extract \
  --image "$PRIVATE_TRIAL_DIR/bootB-after-trial.bin" \
  --output "$PRIVATE_TRIAL_DIR/startup-snapshot.log"
```

The workflow must compare bytes outside the record window, restore the original inactive payloads and complete environment even if no snapshot is valid, and verify original hashes, normal A startup, a clear one-time flag, idle state and zero heater targets. The offline extractor does not install or restore printer payloads.

## Offline validation

Run the unit suite and the ARM smoke test using an unarmed diagnostic image:

```sh
python3 -m unittest discover -s tests -v
python3 tools/kernel-test/host/smoke-slot-log.py --image work/diagnostic/image \
  --output work/diagnostic/slot-log-valid --case valid
```

Use a fresh output directory for each case. Additional cases are `power-cut`, `unarmed`, `bad-prefix`, `wrong-label`, `dirty-window`, `oversized`, `missing-flag` and `read-only`. The script creates its own disposable GPT disk; it accepts no host disk argument. It verifies that writes stay within the record window, including unchanged GPT, simulated A/environment partitions, kernel bytes and marker. The power-cut case uses a separate fault-injected binary that stops after flushing the payload but before committing its header. That binary is never included in a diagnostic package.

Snapshots can contain printer identifiers and other private kernel output. Keep the snapshot and VM/printer evidence private; publish only sanitized findings.
