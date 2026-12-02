# Run the K2 kernel compatibility check

This guide is for printer owners running the K2 kernel compatibility check
from loaded stock Creality firmware. The check verifies whether the selected
K2 Unlocked kernel boots and completes the checks included in the release.
This gives you a way to find compatibility problems before installing
K2 Unlocked firmware.

**Start with stock Creality firmware running on the printer.** Open a root
SSH session to that stock system. Run both the setup and start commands in
that session. After the check reboots, reconnect to stock Creality to report
the result.

## Before you begin

- Confirm that the release identifies your printer model and stock firmware.
  Use a release that includes a qualified boot workflow.
- Confirm root SSH access to the original firmware and Internet access from
  the printer to GitHub. See the [Creality SSH guide](https://bbraeu.github.io/Creality-Helper-Script-Wiki-K2/firmwares/ssh-connection/).
- Finish any print, set heater targets to zero, and let the printer cool.
  Stay near its power switch until the report finishes.
- Read [Recover after the check](../recovery/kernel-test.md).

The check verifies eligibility, backs up the inactive firmware payloads, and
requests a one-time boot while keeping the normal boot selection. Reporting
verifies restoration before backup cleanup. See
[how the check reduces risk](../compatibility-check/README.md#how-the-check-reduces-risk).

> [!WARNING]
> The trial writes to printer storage. A failure can cause data loss, leave
> the printer unable to boot, or damage hardware. Recovery depends on the
> original firmware, bootloader, and hardware remaining functional.

### No warranty or obligation to repair

The tool, test images and instructions are provided "as is", without warranty,
to the extent permitted by applicable law. You accept the risks of running the
test, including damage to the printer, loss of data and recovery costs.

To the extent permitted by applicable law, the project's authors, contributors
and distributors are not liable for losses or damage arising from use of the
test and have no obligation to provide support, recovery, repairs, replacement
hardware or compensation, unless separately agreed in writing or required by
law. Reporting a problem does not create such an obligation.

## Set up the check

1. Get `kernel-test-install.py` from the
   [Platform releases page](https://github.com/carmanspb/k2-unlocked-platform/releases).
   Make it available in your printer's SSH session.
2. In the stock Creality SSH session, run the installer.

   ```sh
   python3 kernel-test-install.py
   ```

   The installer selects the newest published release with the required
   assets. It verifies the downloads and requires a qualified boot workflow
   for automatic setup. To select an exact tag, run
   `python3 kernel-test-install.py --release RELEASE_TAG`. Replace
   `RELEASE_TAG` with the published tag you want to test.

3. Check the installed release and workflow.

   ```sh
   cd /mnt/UDISK/k2-unlocked/kernel-test
   ./kernel-test --info
   ```

   If the bundle supplies setup tools only, stop here. Keep this directory
   until the report verifies restoration.

## Start the check

1. While stock Creality is running, run `./kernel-test --start` from the test
   directory. If preflight blocks the trial, keep the message and stop.
2. Read the warning and note the recovery wait. To authorize the trial, type
   `I ACCEPT THE RISKS, INCLUDING POTENTIAL DAMAGE`.
3. Let the printer run the checks. Startup verifies the kernel, model-specific
   device tree, and trial filesystem. It records a short kernel log and basic
   CPU and memory information.

   If the screen shows an interactive touch test, tap each of the five
   targets as it appears. The test needs your input to verify that touches
   register at the displayed locations. A bundle without this test proceeds
   automatically.

   The tool backs up the inactive firmware space, writes the test payloads
   there, and requests a one-time boot. Your SSH session closes during the
   reboot. The normal boot selection stays in place.

## Get the result

1. After the original firmware returns, reconnect over SSH.
2. In the same test directory, run `./kernel-test --report`.
3. Confirm that the report says restoration verified. If it cannot verify
   restoration or SSH does not return within the recorded wait, follow
   [Recover after the check](../recovery/kernel-test.md).

A pass covers this kernel, printer, and the checks completed. If the result is
failed or inconclusive and the tool produces an issue ZIP, review it before
attaching it to a [compatibility issue](https://github.com/carmanspb/k2-unlocked/issues/new/choose).
Depending on the bundle, it can contain identifying information such as a
serial number or MAC address. Keep raw logs, credentials, and recovery backups
private.
