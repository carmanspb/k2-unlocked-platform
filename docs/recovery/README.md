# Recovery

The K2 kernel compatibility check starts from loaded stock Creality
firmware and attempts to return to it after the checks finish. If you're waiting for a printer to return,
follow [Recover after the check](kernel-test.md).

## Return to stock firmware

The bootloader consumes a qualified one-time request before starting the
candidate. The normal slot remains selected. If the trial hangs after the
request is consumed, a power cycle is expected to boot the original slot.
This depends on the bootloader, stock payloads, and hardware remaining
functional.

After stock firmware boots, keep the original test folder. The report command
uses its journal and backups to reconcile the temporary boot request and
restore the inactive payloads. The tool retains recovery state if it cannot
verify restoration.
