# K2 kernel compatibility check

Use this reference to understand what the check tells you before trying
K2 Unlocked firmware. The check starts from loaded stock Creality firmware.
For the steps to run it, see the
[printer owner's guide](../user-guide/kernel-compatibility.md).

## Why run the check?

The check lets you find boot or hardware compatibility problems before you
install K2 Unlocked firmware. It verifies whether the selected kernel starts
on your printer and completes the release's checks. A pass applies to that
kernel, printer, and set of checks.

## How the check reduces risk

1. The installer verifies the downloaded files. Before staging, the tool checks
   that the release supports your printer and stock firmware, then asks you
   to acknowledge the risks.
2. The tool backs up the inactive firmware payloads and verifies the staged
   writes before requesting a one-time boot. The normal boot selection stays
   on the original firmware.
3. After the original firmware returns, the report restores and verifies the
   inactive payloads before removing the backups.

A package without a qualified boot workflow can be inspected without starting
a trial.

## What can still go wrong?

> [!WARNING]
> The check writes to the printer's storage and boots a kernel on real
> hardware. A failure can cause data loss, prevent the printer from booting,
> or damage hardware. A power cycle may help if automatic return fails,
> but recovery depends on the stock boot path and hardware still working.

Keep the original test folder until restoration is verified. See
[Recover after the check](../recovery/kernel-test.md) if the printer fails
to return or the report cannot finish.

## Result meanings

| Result | Meaning |
| --- | --- |
| Passed | The checks completed for this kernel and printer. |
| Failed | The tool recorded a fault or a result that disagreed with the expected boot. |
| Inconclusive | The tool could not gather enough reliable evidence. |
