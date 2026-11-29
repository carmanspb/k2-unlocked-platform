# Diagnostic B-tail snapshots

The optional B-tail logger retains an early startup snapshot when USB reporting is unavailable. It uses a marked, otherwise unused window in kernel slot B. It does not mount shared storage or write kernel A, rootfs partitions, the environment, identity or calibration data.

This path still requires Linux, internal MMC and diagnostic init to start. An empty record cannot identify an earlier failure. The snapshot contains kernel identity, early init output, the USB setup result and kernel messages; it precedes shared-storage preparation and does not prove that later startup completed.

## Format and write limits

The supported printer layout has a 16 MiB `bootB` partition at `mmcblk0p5`. The final 2 MiB form the log window:

| Range within B | Purpose |
| --- | --- |
| 0–14 MiB | Existing boot image; never written by the logger |
| 14 MiB–14 MiB + 4 KiB | Immutable marker and geometry checks |
| Next 4 KiB | Record header, committed last |
| Remaining window | One bounded snapshot |

Preparation refuses a boot payload that overlaps this window or a window containing any nonzero byte. The writer requires `k2_slot_log=1` in the boot command line, an internal MMC target, partition number/name/size checks, matching block-device numbers, an exclusive lock, a valid marker and an unchanged image-prefix CRC. It never clears a block read-only flag. A used or partially written record cannot be overwritten.

The payload is flushed before its commit header. Recovery rejects incomplete headers, invalid lengths, checksum failures and unexpected trailing data. CRC-32 detects corrupt or incomplete records; trial provenance comes from the manifest's SHA-256, verified backups and full staged-image read-back.

The writer also supports `vda5` on the explicit `linux,dummy-virt` ARM test platform. Its `--fixture` mode accepts only an owned, private, single-link regular file of the exact slot size. Neither interface accepts an arbitrary block-device path.

The kernel builder and image assembler require `FILE_LOCKING` in the resolved diagnostic configuration so the exclusive-writer check is available.

## Local preparation and recovery

Set `PRIVATE_TRIAL_DIR` to a private directory outside the checkout, with mode `0700`. Keep raw images, logs and backups there. The commands below operate on regular files only and never contact a printer.

For an existing verified stock B image whose tail is unused:

```sh
python3 scripts/slot-log.py prepare \
  --image "$PRIVATE_TRIAL_DIR/bootB-original.bin" \
  --output "$PRIVATE_TRIAL_DIR/bootB-marked.bin"
```

For a custom diagnostic image, add `--slot-log` when assembling either tree layout. The assembler adds the marker and header boot flag. With `--device-tree appended`, it also places the explicit flag in `/chosen/bootargs`, preserving existing arguments, hardware properties and the reservation map. This is necessary because Linux does not inherit bootloader edits from a passed tree when it selects an appended tree. The manifest records the flag source. For appended trees, validate the compiled selection instructions and run the VM argument regression:

```sh
python3 scripts/smoke-appended-handoff.py --image work/diagnostic/image \
  --output work/diagnostic/appended-handoff --qemu qemu-system-arm
```

The VM substitutes a QEMU virt hardware tree, checks startup and retention of the explicit snapshot flag, and confirms that a conflicting passed-tree marker is ignored. It does not qualify T113 hardware.

With `--device-tree bootloader`, the trial must separately qualify control-tree selection; reading the image alone does not select its DTB.

Qualify logging with the [stock-kernel control](stock-diagnostics.md) before relying on it for a custom trial. Use the existing backed-up B-only staging and qualified one-time boot procedure. Keep normal A selectors unchanged, verify the complete staged image and schedule power-cycle recovery. A stock-only control boots kernel A; it can mark B's unused tail without changing either stock kernel payload.

After returning to stock A, read B into a private regular file **before restoring B**, then recover the snapshot:

```sh
python3 scripts/slot-log.py extract \
  --image "$PRIVATE_TRIAL_DIR/bootB-after-trial.bin" \
  --output "$PRIVATE_TRIAL_DIR/startup-snapshot.log"
```

Compare every byte outside the record window with the staged image. Restore the original B and complete environment even if recovery finds no valid snapshot. Verify original A/B hashes, normal A startup, a clear one-time flag, idle state and zero heater targets. Remove temporary control tools and USB capture configuration. These development tools do not automate deployment or replace that recovery procedure.

## Offline validation

Run the unit suite and the ARM smoke test using an unarmed diagnostic image:

```sh
python3 -m unittest discover -s tests -v
python3 scripts/smoke-slot-log.py --image work/diagnostic/image \
  --output work/diagnostic/slot-log-valid --case valid
```

Use a fresh output directory for each case. Additional cases are `power-cut`, `unarmed`, `bad-prefix`, `wrong-label`, `dirty-window`, `oversized`, `missing-flag` and `read-only`. The script creates its own disposable GPT disk; it accepts no host disk argument. It verifies that writes stay within the record window, including unchanged GPT, simulated A/environment partitions, kernel bytes and marker. The power-cut case uses a separate fault-injected binary that stops after flushing the payload but before committing its header. That binary is never included in a diagnostic package.

Snapshots can contain printer identifiers and other private kernel output. Keep the snapshot and VM/printer evidence private; publish only sanitized findings.
