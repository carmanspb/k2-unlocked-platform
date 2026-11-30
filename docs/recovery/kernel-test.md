# Recovering from a kernel compatibility check

A kernel check can hang before it saves logs or requests a reboot. Recovery is not guaranteed. A working original slot and a successful previous trial do not prove that every kernel failure is recoverable.

## When SSH does not return

1. Wait for the limit displayed by the installed tool before the trial. Its release manifest sets the allowance for checks, final log writing and stock startup; the candidate's own reboot timer is not the full recovery deadline.
2. If SSH is still unavailable, switch the printer off, wait 10–15 seconds, then switch it on.
3. Reconnect through SSH to the original firmware. In the installed tool directory, run `./kernel-test --report --manual-recovery`. The flag records that automatic return failed, even if the kernel checks themselves completed.
4. Read the result before starting another check. If an issue ZIP was created, review it before sharing: it contains the machine serial number and MAC addresses.

The qualified one-time boot mechanism consumes its trial request before entering the candidate kernel. The original normal boot selectors stay unchanged. A subsequent power cycle is therefore expected to select the original firmware. This depends on the bootloader and original firmware remaining functional; it is not a recovery guarantee.

The paired backend is restricted to the qualified A-default K2 Plus layout.
Do not apply its partition names or fallback expectations to Pro, base K2,
another board revision or a B-default setup without
[separate qualification](../development/kernel-validation.md#model-specific-qualification).
Creality's shared normal-update procedure does not qualify this recovery route.

The report stage verifies the original running firmware and kernel, restores the inactive payloads from their private backups, restores the changed trial handlers, and checks their readback. A paired kernel/rootfs trial restores both complete inactive payloads and verifies all four original payload hashes. It retains backups if restoration cannot be verified. Do not delete the tool folder, replace its files or rerun setup while recovery is pending.

## When the original firmware is unavailable

Stop testing. Do not erase partitions, rewrite bootloader settings, copy another printer's identity or repeatedly attempt installations. Keep the private tool directory and recovery backups intact. Report the failure and printer model in the [main K2 Unlocked tracker](https://github.com/carmanspb/k2-unlocked/issues/new/choose), following the [reporting guide](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/bug-reports.md); share only the generated issue ZIP after reviewing its contents.

This procedure does not establish a USB recovery or unbricking method. A printer that cannot reach its bootloader or original firmware may require additional board-specific recovery work. Do not assume that a firmware installer can repair damaged identity storage or hardware.

## Stock-only data control

`--qualify-pair-recovery` stays on the installed firmware while staging and
restoring inactive-slot data. It never requests a candidate boot or changes the
normal boot selectors. If the command fails or SSH disconnects, reconnect to
stock and run `./kernel-test --report` from the same package. A power cycle may
be needed after a storage or system failure; recovery is still not guaranteed.

The report restores both complete inactive payloads, checks all four original
payload hashes and verifies unchanged factory layout, boot environment and
stock inventory. Failed or inconclusive restoration retains backups. A cleanup
interruption after verified restoration resumes from the saved proof; do not
replace the package while this is pending. See the [stock control workflow](../../tools/kernel-test/README.md#stock-only-paired-recovery-control).
