# Run the K2 kernel compatibility check

## Why do I need to do this?

The kernel is fully custom build specifically for **K2Plus** and **K2Pro**.
It was fully tested on my Creality K2 Plus. But this does not guarantee that Creality did
not silently introduce new mainboard revision, that use different hardware components.
Hardware revisions, including mainboards with different components, may behave differently.

Another limitation is in the kernel, that Creality FW uses.
It does not allow proper test of another kernel in memory.

Running this compatibility check will help you to make sure that new kernel will safely start after
full K2Unlocked fw installation.

As the kernel was not excessively tested on **K2Pro**, this compatibility check helps to minimize
risks of issues during K2Unlocked installation on that printer model.

Compatibility check also gathers logs, that can help narrow down root cause of inconclusive or failed
reports and potentially bring support for those cases in the future,

## No warranty or obligation to repair

The tool, test images and instructions are provided "as is", without warranty,
to the extent permitted by applicable law. You accept the risks of running the
test, including damage to the printer, loss of data and recovery costs.

To the extent permitted by applicable law, the project's authors, contributors
and distributors are not liable for losses or damage arising from use of the
test and have no obligation to provide support, recovery, repairs, replacement
hardware or compensation, unless separately agreed in writing or required by
law. Reporting a problem does not create such an obligation.

## How the check protects your stock installation

Supported Creality K2 printers have two firmware slots, A and B. The tool
checks which slot is currently running and confirms that it is also the
default boot slot. If you start from A, the check uses B. If you start
from B, it uses A. The slot you started from keeps its firmware and stays the default.
The tool stops before staging if the release does not support your boot setup.

The tool backs up the inactive slot's kernel and root filesystem before
writing the test files. It reads back those writes, then asks the bootloader
to use that slot once. The temporary request uses the existing bootloader
settings. The bootloader itself, partition layout, factory identity storage,
and default slot selection stay intact.

After the printer returns to stock Creality, the report command restores the inactive slot and verifies the restoration before deleting
the backups.

## What does it check?

| Check | What does it show |
| --- | --- |
| Model and stock boot setup | Whether used kernel supports your printer and its current boot setup. |
| A and B firmware slots | Both slots must have their expected kernel and root filesystem partitions before the test can start. |
| Default boot slot | Whether the running slot matches the default before staging and whether that default is still the same after the test. |
| Kernel and test filesystem | Whether the expected kernel starts and mounts the test filesystem read-only. |
| Device tree | Whether the kernel selected the hardware description for your printer model. |
| Startup evidence | Which CPU cores are online, how much RAM the kernel sees, and what the bounded startup log recorded. |
| Touchscreen found | Whether the test kernel detects a direct multitouch input device. |
| Touchscreen input verified | Tap each of the five targets as it appears. If you try a target and the screen fails to register the tap, the touch input check failed. If you skip the targets, touch input remains inconclusive. The report records the number of targets that registered. |
| UDISK | Whether the kernel can mount UDISK read-only with journal replay disabled. A successful mount passes. An unclean filesystem is reported separately. |
| Return and restoration | Whether stock Creality starts again and the inactive slot matches its backup. |

A pass applies to kernel kernel, printer, and the checks the release ran.
It gives no result for printing, motion, or heating.

## What if the printer hangs?

Follow the [recovery steps](#recovery) if stock Creality does not return
within the wait shown before the test.

**There is still a risk.** The check writes to printer storage and boots a
different kernel. A failure can cause data loss, prevent the printer from
booting, or damage hardware. Keep the test directory and backups until the
report verifies restoration.

## Before you begin

- Confirm that the release covers your model and stock firmware and supports running the compatibility check.
- Confirm root SSH access to stock Creality and Internet access from the printer to GitHub. [Creality SSH guide](https://bbraeu.github.io/Creality-Helper-Script-Wiki-K2/firmwares/ssh-connection/)
- Make sure you have at least 500 MB on /mnt/UDISK for the compatibility test files and logs
  ```sh
  df -h /mnt/UDISK
  ```
- Finish any print, set heater targets to zero, and let the printer cool. Stay near the power switch.
- Be ready to be near the printer when script switch printer to kernel test. It will notify you.


## Set up the check

Paste the whole block into your stock Creality SSH session. The first Python
command saves the launcher as `kernel-test.py`. The final command runs it
to download and unpack the test files.

```sh
umask 077
mkdir -p /mnt/UDISK/k2-unlocked/kernel-test &&
cd /mnt/UDISK/k2-unlocked/kernel-test &&
python3 -c "from urllib.request import urlretrieve; urlretrieve('https://raw.githubusercontent.com/carmanspb/k2-unlocked-platform/main/compatibility-check/installer/install.py', 'kernel-test.py')" &&
python3 kernel-test.py
```

On first setup, `python3 kernel-test.py` downloads `kernel-test.zip` and its
checksum from the latest published release that contains the check. The ZIP
contains the test kernel image, test root filesystem, and scripts. The
launcher verifies it and unpacks those files into `bundle/`. Wait for
**Installed kernel-test** before starting the check. Setup leaves the printer
running stock Creality.

Keep both directories private and root-owned. Keep an existing installation
until recovery and reporting are complete.

To set up a specific published release, replace the last setup command with
`python3 kernel-test.py --release RELEASE_TAG` and use the exact tag,
including its `v` prefix. Use `--info` to inspect an installed check.

### Test a draft release

On a computer signed into GitHub with access to the draft, download
`kernel-test.py`, `kernel-test.zip`, and `kernel-test.zip.sha256` from the
draft's Assets list. Transfer the three files to the printer's private test
directory from the setup step. In that directory, run the following command
with the exact draft tag in place of `RELEASE_TAG`.

```sh
python3 kernel-test.py --release RELEASE_TAG --archive kernel-test.zip \
  --sha256 "$(cut -d ' ' -f 1 kernel-test.zip.sha256)"
```

Draft assets require GitHub access. With the local ZIP and checksum, the
launcher can verify and unpack the draft without signing in from the printer.

If the bundle supplies setup tools only, stop here. Keep this directory
until the report verifies restoration.

## Start the check

1. From the test directory, run `python3 kernel-test.py --start`. This uses the
   images already unpacked in `bundle/`. If preflight blocks the trial, keep
   the message and stop.
2. Read the warning and note the recovery wait. To authorize the trial, type
   `I ACCEPT THE RISKS, INCLUDING POTENTIAL DAMAGE`.
3. Let the printer run the checks. Your SSH session closes during reboot.
   At the printer, tap each of the five targets as it appears. The test
   continues after all five taps register or after five minutes. A skipped
   touch check leaves touch input unverified and does not affect the overall
   kernel verdict. The report cannot tell whether an unregistered tap
   was attempted.

After the tool says it is restarting the printer and SSH disconnects, wait up to 10 minutes.

If stock Creality has not returned and you still cannot reconnect over SSH, turn the printer off,
wait 10–15 seconds, then turn it back on. Follow steps 3-4 in [recovery section](#recovery)


## Get the result

1. After stock Creality returns, reconnect to it over SSH.
2. Go to thesame test dirrectory and get result
   ```sh
    cd /mnt/UDISK/k2-unlocked/kernel-test && python3 kernel-test.py --report
   ```
3. Running report will take some time as it also restires the contents of the slot used for compatibility check.
   Confirm that the report says restoration verified. If it cannot verify
   restoration or SSH does not return within the recorded wait, follow
   the [recovery steps](#recovery).

   A pass covers this kernel, printer, and the checks completed. The report
   saves any early checkpoint and full startup log it recovered in a
   [results ZIP](#what-is-in-the-results-zip) in
   `results/` alongside `kernel-test.py`, named `compatibility-check-<kernel>-sn<last-four>-<timestamp>.zip`.
    After the [results ZIP](#what-is-in-the-results-zip) is saved and restoration is verified, the tool removes its temporary
    working files. If restoration cannot be verified, keep the test directory
    and its recovery files.

    If the result is failed or inconclusive, review the [results ZIP](#what-is-in-the-results-zip) before attaching it
    to a [compatibility issue](https://github.com/carmanspb/k2-unlocked/issues/new/choose).

## What is in the results ZIP?

| File | Contents |
| --- | --- |
| `summary.txt` | The verdict and checklist shown by the report command. |
| `result.json` | The kernel version, verdict, reason, and individual check results. |
| `startup.log`, `early-startup.log`, `device-tree-checkpoint.log` | Startup evidence recovered from the trial. A log is included when it was available. |
| `boot-state-before-restore.json` | The default and trial slots and the status of the one-time boot request before recovery. |
| `staging-diagnostics.json`, `recovery-timing.json` | Available staging checks and recovery timing. |


## Recovery

1. Allow up to 10 minutes from the restart and SSH disconnection for stock Creality to return.
2. If SSH is still unavailable, turn the printer off, wait 10 to 15 seconds,
   and turn it on. The original firmware should start if the one-time request
   was consumed and the normal boot route is healthy.
3. After the original firmware is running, reconnect over SSH and report
   the manual recovery.

   ```sh
   cd /mnt/UDISK/k2-unlocked/kernel-test
   python3 kernel-test.py --report --manual-recovery
   ```

   If the original firmware returned on its own, run `python3 kernel-test.py --report`.
   For an older flat bundle, use `./kernel-test --report` from its original
   directory. Add `--manual-recovery` if you power-cycled the printer.

4. Confirm that the report verifies restoration. If reporting stops, run the
   same report command again from the same directory. Keep its backups until
   restoration is verified.

If stock Creality still will not boot, see [USB firmware recovery](#if-the-original-firmware-still-will-not-start).

## If the original firmware still will not start

If stock firmware still cannot boot after a power cycle, stock SSH and
the report command are unavailable. Recovery may require reflashing stock
firmware from a computer over the board's USB service connection. Flashing
can erase printer data.

- **K2 Plus:** Use the model-specific recovery image and instructions from the
  [official Creality K2 Plus firmware flashing procedure](https://wiki.creality.com/en/k2-flagship-series/k2-plus/firmware-flashing).
- **K2 Pro:** Ask Creality Support for the recovery procedure and image for
  your model. The linked flashing procedure is for the K2 Plus.
