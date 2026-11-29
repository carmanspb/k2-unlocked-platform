# Recovering from a kernel compatibility check

A kernel check can hang before it saves logs or requests a reboot. Recovery is not guaranteed. A working original slot and a successful previous trial do not prove that every kernel failure is recoverable.

## When SSH does not return

1. Use the wait displayed before the trial: up to **3 minutes** for a normal check or **6 minutes 30 seconds** for the supervised touch/network check. Logs are saved during the trial; this allowance includes bounded checks, final log writing and stock startup.
2. If SSH is still unavailable, switch the printer off, wait 10–15 seconds, then switch it on.
3. Reconnect through SSH to the original firmware. In the installed tool directory, run `./kernel-test --report --manual-recovery`. The flag records that automatic return failed, even if the kernel checks themselves completed.
4. Read the result before starting another check. If an issue ZIP was created, review it before sharing: it contains the machine serial number and MAC addresses.

The qualified one-time boot mechanism consumes its trial request before entering the candidate kernel. The original normal boot selectors stay unchanged. A subsequent power cycle is therefore expected to select the original firmware. This depends on the bootloader and original firmware remaining functional; it is not a recovery guarantee.

The report stage verifies the original running firmware and kernel, restores the inactive kernel from its private backup, restores the changed trial handlers, and checks their readback. It retains backups if restoration cannot be verified. Do not delete the tool folder, replace its files or rerun setup while recovery is pending.

## When the original firmware is unavailable

Stop testing. Do not erase partitions, rewrite bootloader settings, copy another printer's identity or repeatedly attempt installations. Keep the private tool directory and recovery backups intact. Describe the failure and the printer model in an issue in the K2 Unlocked platform fork; share only the generated issue ZIP after reviewing its contents.

This procedure does not establish a USB recovery or unbricking method. A printer that cannot reach its bootloader or original firmware may require additional board-specific recovery work. Do not assume that a firmware installer can repair damaged identity storage or hardware.
