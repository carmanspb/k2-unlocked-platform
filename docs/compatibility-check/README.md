# K2 kernel compatibility check

Use this reference to understand what the check tells you before trying
K2 Unlocked firmware. The check starts from loaded stock Creality firmware.
For the steps to run it, see the
[printer owner's guide](../user-guide/kernel-compatibility.md).

## Release assets

| File | Purpose |
| --- | --- |
| `kernel-test-install.py` | Downloads and sets up the selected release bundle from stock Creality. |
| `kernel-test.zip` | Contains the check tool and release manifest. A bundle eligible to boot the check includes the exact shared kernel, matching test filesystem, and qualification record. |
| `kernel-test.zip.sha256` | Contains the ZIP digest the launcher verifies before unpacking. |

See [Package the K2 kernel compatibility check](../development/compatibility-build.md)
for the build command and output paths.

## Why run the check?

The check lets you find boot or hardware compatibility problems before you
install K2 Unlocked firmware. It verifies whether the selected kernel starts
on your printer and completes the release's checks. A pass applies to that
kernel, printer, and set of checks.

## What the check verifies

| Stage | Evidence |
| --- | --- |
| Before reboot | The tool checks model and stock boot inputs, confirms the running slot matches the default boot slot, verifies the package, and reads back the staged payloads. |
| During startup | The bundled runtime checks the running kernel release, selected device tree, and expected read-only root filesystem. It records online CPU cores, visible memory, and a bounded kernel log. |
| Back on stock firmware | The report checks that the original default boot slot is still selected and verifies restoration before backup cleanup. |

The current release bundle builder's startup runtime runs without operator
input. A release that includes an interactive touchscreen check shows five
targets in sequence. The operator taps each target as it appears so the check
can verify that touches register in the displayed areas. Input device
enumeration alone cannot verify this.

## How the check reduces risk

1. The installer verifies the downloaded files. Before staging, the tool checks
   that the release supports your printer and stock firmware, then asks you
   to acknowledge the risks.
2. The tool backs up the inactive firmware payloads and verifies the staged
   writes before requesting a one-time boot. The tool checks which slot is
   running and confirms that it matches the default boot slot. If that slot
   is A, it stages B. If it is B, it stages A. The starting slot stays the
   default. The tool uses the existing
   bootloader's settings for the temporary request. The bootloader itself,
   partition layout, and factory identity storage stay intact.
3. After the original firmware returns, the report restores and verifies the
   inactive payloads before removing the backups.

A package without a qualified boot workflow can be inspected without starting
a trial.

## What can still go wrong?

> [!WARNING]
> The check writes to the printer's storage and boots a kernel on real
> hardware. A failure can cause data loss, prevent the printer from booting,
> or damage hardware. If the bootloader consumed the one-time request and
> the stock boot path still works, a power cycle should start stock Creality.
> Follow the recovery guide if it does not return.

Keep the original test folder until restoration is verified. See
[Recover after the check](../recovery/kernel-test.md) if the printer fails
to return or the report cannot finish.

## Result meanings

| Result | Meaning |
| --- | --- |
| Passed | The checks completed for this kernel and printer. |
| Failed | The tool recorded a fault or a result that disagreed with the expected boot. |
| Inconclusive | The tool could not gather enough reliable evidence. |
