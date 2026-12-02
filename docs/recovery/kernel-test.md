# Recovering from a kernel compatibility check

Use this procedure when a `kernel-test` trial does not return normally, reporting is
interrupted, or restoration is incomplete. You need the original installed bundle and
its private state/backups. A different download cannot replace that recovery state.

The compatibility workflow temporarily stages a candidate in the inactive slot, requests
a one-time boot and later restores the original payloads. It is separate from installing
the normal distribution or leaving a developer image running.

## If SSH has not returned

1. Wait for the recovery limit printed before the trial. That allowance includes
   checks, final log writing and original-firmware startup. The candidate's reboot
   timer alone is not the full waiting period.
2. If SSH is still unavailable, switch the printer off, wait 10–15 seconds, then
   switch it on.
3. Reconnect to the original firmware through SSH. Return to the same installed
   bundle directory and run:

   ```sh
   ./kernel-test --report --manual-recovery
   ```

4. Read the result before attempting another trial. Manual recovery means that
   automatic return failed, even if the candidate's individual checks passed.

For an automatic return, run the same command without `--manual-recovery`:

```sh
./kernel-test --report
```

## Why a power cycle can return to the original firmware

The qualified bootloader route consumes the one-time request before entering the
candidate. The normal boot selectors remain unchanged, so the next power cycle is
expected to use the original firmware rather than retry the candidate.

This is not guaranteed recovery. A kernel can hang before logging starts or before it
requests return. Recovery also depends on the original firmware, bootloader and hardware
remaining functional.

The paired backend accepts the qualified A-default K2 Plus layout. Its partition names
and fallback expectations do not apply to Pro, base K2, a different board revision or a
B-default setup without [model-specific
qualification](../development/kernel-validation.md#model-specific-qualification).
Creality's normal USB-update procedure does not establish this one-time route.

## What reporting restores

Reporting verifies the original running firmware, reads the bounded trial logs, restores
inactive payloads from the private backups, and restores/readbacks the temporary trial
handlers. A paired trial restores both inactive kernel and rootfs and verifies all four
original payload hashes, factory layout and normal boot state.

The tool retains backups when restoration cannot be verified. An interrupted report can
be retried from the same bundle; an interruption during cleanup can resume from its
recorded restoration proof. Keep the folder intact until the report confirms
restoration. Reinstalling over it, replacing files or deleting backups can remove the
information needed to recover.

If the tool reports an armed request that was never consumed, follow its
original-firmware return instructions and run reporting again after that boot. A
cancelled trial is not a compatibility pass. Manual partition or bootloader edits would
invalidate the recorded state on which reporting relies.

## If the original firmware still will not start

Stop the trial sequence and retain its private bundle and backups. Repeated installation
attempts, partition erasure or copying another printer's identity can make recovery
harder. A printer that cannot reach its bootloader or original firmware needs a
model-specific service/recovery procedure; this guide does not establish a mainboard USB
unbricking method.

Report the failure and model through the [main K2 Unlocked
tracker](https://github.com/carmanspb/k2-unlocked/issues/new/choose), following the
[reporting
guide](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/bug-reports.md).
Review the generated issue ZIP before sharing: it contains the machine serial and MAC
addresses. Keep raw evidence, credentials and recovery backups private. Missing logs
describe an evidence gap, not the cause of the boot failure.

## Interrupted stock-only data control

`--qualify-pair-recovery` backs up, stages and restores inactive data while the printer
stays on its installed firmware. It requests no candidate boot and changes no normal
slot selectors.

If that command fails or SSH disconnects, reconnect to the installed firmware and run
`./kernel-test --report` from the same package. A power cycle may still be needed after
a system/storage failure. Reporting verifies original payloads, layout, boot environment
and stock inventory before removing recovery backups.

See the [stock control
interface](../../compatibility-check/README.md#stock-only-paired-recovery-control) for its
prerequisites. A passed data control checks restoration; it does not qualify a new
kernel boot, radio or physical reset.
