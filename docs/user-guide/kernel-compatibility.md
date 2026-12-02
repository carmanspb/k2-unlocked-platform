# Run the K2 kernel compatibility check

**Start with stock Creality firmware running on the printer.** Run setup and
start over root SSH on that system. The check temporarily boots the K2
Unlocked kernel so you can see whether it starts on your printer before
installing the firmware.

## No warranty or obligation to repair

The tool, test images and instructions are provided "as is", without warranty,
to the extent permitted by applicable law. You accept the risks of running the
test, including damage to the printer, loss of data and recovery costs.

To the extent permitted by applicable law, the project's authors, contributors
and distributors are not liable for losses or damage arising from use of the
test and have no obligation to provide support, recovery, repairs, replacement
hardware or compensation, unless separately agreed in writing or required by
law. Reporting a problem does not create such an obligation.



## What does make this compatibility check relatively save?

Supported Creality K2 printers have two firmware slots, A and B. The tool
checks which slot is currently running and confirms that it is also the
default for boot. If you start from A, it tests from B. If you start from B, it tests
from A. The slot you started from keeps its firmware and stays the default.
The tool stops before staging if the release hasn't qualified your boot setup.

The tool backs up the inactive slot's kernel and root filesystem before
writing the test files. It reads back those writes, then asks the bootloader
to use that slot once. The temporary request uses the existing bootloader
settings. The bootloader itself, partition layout, factory identity storage,
and default slot selection stay intact.

After printer returns to Creality fw, the report command
restores the inactive slot and verifies the restoration before deleting
the backups.

## What does it check?

| Check | What you learn |
| --- | --- |
| Model and stock boot setup | Whether the release supports your printer and its current boot setup. |
| Default boot slot | Whether the running slot matches the default before staging and whether that default is still the same after the test. |
| Kernel and test filesystem | Whether the expected kernel starts and mounts the test filesystem read-only. |
| Device tree | Whether the kernel selected the hardware description for your printer model. |
| Startup evidence | Which CPU cores are online, how much RAM the kernel sees, and what the bounded startup log recorded. |
| Touchscreen, when included in the release | Whether the screen shows five targets and registers a tap at each location. The basic startup check runs automatically without touch input. |
| Return and restoration | Whether stock Creality starts again and the inactive slot matches its backup. |

A pass applies to this kernel, printer, and the checks the release ran.
It gives no result for printing, motion, or heating.

## What if the printer hangs?

Wait for the full recovery period shown before the test. If stock Creality
still hasn't returned, use the [power-cycle procedure](../recovery/kernel-test.md).
If the bootloader consumed the one-time request and the stock boot path is
healthy, the printer should boot the original slot on the next power-on.

**There is still a risk.** The check writes to printer storage and boots a
different kernel. A failure can cause data loss, prevent the printer from
booting, or damage hardware. A power cycle cannot repair a damaged boot
path. Keep the test directory and backups until the report verifies
restoration.

If stock Creality still cannot boot after a power cycle, SSH reporting is
unavailable. See [USB firmware recovery](../recovery/kernel-test.md#if-the-original-firmware-still-will-not-start).

## Before you begin

- Confirm that the release covers your model and stock firmware and includes a qualified boot workflow.
- Confirm root SSH access to stock Creality and Internet access from the printer to GitHub. [Creality SSH guide](https://bbraeu.github.io/Creality-Helper-Script-Wiki-K2/firmwares/ssh-connection/)
- Finish any print, set heater targets to zero, and let the printer cool. Stay near the power switch.

## Set up the check

Once the Platform repository is public and the launcher is on `main`, run
this in your stock Creality SSH session.

```sh
mkdir -p -m 700 /mnt/UDISK/k2-unlocked &&
cd /mnt/UDISK/k2-unlocked &&
python3 -c "from urllib.request import urlretrieve; urlretrieve('https://raw.githubusercontent.com/carmanspb/k2-unlocked-platform/main/compatibility-check/installer/install.py', 'kernel-test-install.py')" &&
python3 kernel-test-install.py
```

The command saves the launcher in `/mnt/UDISK/k2-unlocked/` for convenience.
If that directory already exists, make sure it is root-owned and has
permissions `0700` before running setup.
You can run the launcher from another folder. It finds the newest published
release with a complete check
bundle, downloads it, verifies its checksum, and sets it up in
`/mnt/UDISK/k2-unlocked/kernel-test`. The test uses this fixed UDISK
folder to find its evidence and backups across reboots. Setup stops if
the selected bundle has
no qualified boot workflow. To choose a specific release, run the
downloaded launcher with its exact tag.

```sh
python3 /mnt/UDISK/k2-unlocked/kernel-test-install.py --release RELEASE_TAG
```

Inspect the installed check before starting it.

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
3. Let the printer run the checks. Your SSH session closes during reboot.
   If the screen shows touch targets, tap each of the five as it appears.

## Get the result

1. After stock Creality returns, reconnect to it over SSH.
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

## No warranty or obligation to repair

The tool, test images and instructions are provided "as is", without warranty,
to the extent permitted by applicable law. You accept the risks of running the
test, including damage to the printer, loss of data and recovery costs.

To the extent permitted by applicable law, the project's authors, contributors
and distributors are not liable for losses or damage arising from use of the
test and have no obligation to provide support, recovery, repairs, replacement
hardware or compensation, unless separately agreed in writing or required by
law. Reporting a problem does not create such an obligation.
