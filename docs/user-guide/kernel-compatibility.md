# K2 kernel compatibility check

**TL;DR**

This check temporarily boots a test kernel on your printer.
When the original Creality software returns, run the report to restore the test slot and see the result.

The K2 Unlocked kernel is fully custom build specifically for **K2Plus** and **K2Pro**.
Running this compatibility check will help you to make sure that new kernel will safely start after
full K2Unlocked fw installation.

Because this kernel was not excessively tested on **K2Pro**, this compatibility check helps to minimize
risks of issues during K2Unlocked installation on that printer model.

Compatibility check also gathers logs, that can help narrow down root cause of inconclusive or failed
reports and potentially bring support for those cases in the future,

[Jump to instructions](#before-you-begin)

## Why should I even care?
K2unlocked kernel was fully tested on my Creality K2 Plus.
Also there is no guarantee that Creality did not silently introduce new mainboard revision, that use different hardware components.
Hardware revisions, including mainboards with different components, may behave differently.
Another limitation is in the kernel, that Creality FW uses. It does not allow proper test of another kernel
in memory as,for example, Ubuntu does.

> [!IMPORTANT]
> Only basic kernel tests were done on K2Pro.

## How exactly the check protects your stock installation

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
| Printer storage (UDISK) | Whether the test kernel can access the printer’s shared storage. |
| Return and restoration | Whether stock Creality starts again and the inactive slot matches its backup. |

A pass applies to kernel kernel, printer, and the checks the release ran.It gives no result for printing, motion, or heating.

## What if the printer hangs?

Follow the [recovery steps](#recovery) if stock Creality does not return
within the wait shown before the test.

**There is still a risk.** The check writes to printer storage and boots a
different kernel. A failure can cause data loss, prevent the printer from
booting, or damage hardware. Keep the test directory and backups until the
report verifies restoration.

## Before you begin

> [!WARNING]
> ### No warranty or obligation to repair
>
> The tool, test images and instructions are provided "as is", without warranty,
> to the extent permitted by applicable law. You accept the risks of running the
> test, including damage to the printer, loss of data and recovery costs.
>
> To the extent permitted by applicable law, the project's authors, contributors
> and distributors are not liable for losses or damage arising from use of the
> test and have no obligation to provide support, recovery, repairs, replacement
> hardware or compensation, unless separately agreed in writing or required by
> law. Reporting a problem does not create such an obligation.

- Confirm root SSH access to stock Creality and Internet access from the printer to GitHub. [Creality SSH guide](https://bbraeu.github.io/Creality-Helper-Script-Wiki-K2/firmwares/ssh-connection/)
- Make sure you have at least 500 MB on /mnt/UDISK for the compatibility test files and logs
  ```sh
  df -h /mnt/UDISK
  ```
- Finish any print, set heater targets to zero, and let the printer cool. Stay near the power switch.
- Be ready to be near the printer when script switch printer to kernel test. It will notify you.


## Set up the check

Paste this block into a root SSH session on stock Creality. It downloads the launcher and verifies and
unpacks the Compatibility Check from the latest stable Platform release,
including the test images.

```sh
umask 077 &&
  mkdir -p /mnt/UDISK/k2-unlocked/kernel-test &&
  cd /mnt/UDISK/k2-unlocked/kernel-test &&
  python3 -c "from urllib.request import urlretrieve; urlretrieve('https://raw.githubusercontent.com/carmanspb/k2-unlocked-platform/main/compatibility-check/installer/install.py', 'kernel-test.py')" &&
  python3 kernel-test.py
```

> [!TIP]
> To select an exact published version, add `--release RELEASE_TAG` to the
> last line. Use the full tag, including any alpha or beta suffix. If no
> stable release is available, you can choose a published prerelease this way.

Wait for `Installed kernel-test` message. If setup fails or says the bundle supplies
setup tools only, stop here.

> [!WARNING]
> If setup finds an existing bundle, finish any pending report or recovery
> first. A completed check removes `bundle/` automatically. Older bundles may
> need to be moved aside after restoration is confirmed.

## Start the check

```sh
cd /mnt/UDISK/k2-unlocked/kernel-test && python3 kernel-test.py --start
```
The script stages the test(it make take a while) and restarts the printer, closing SSH.

> [!NOTE]
> Compatibility test includes touchscreen test, that ask you to touch 5 different targer
> touchscreen targets as they appear. If you skip them, the test continues
> after five minutes and leaves the touchscreen unverified.

> [!IMPORTANT]
> If stock Creality has not returned and SSH is still unavailable
> 10 minutes after restart, follow [Recovery](#recovery).

## Get the result

After reboot is done and stock Creality returns, reconnect over SSH and run:

```sh
cd /mnt/UDISK/k2-unlocked/kernel-test && python3 kernel-test.py --report
```

The report restores the test slot and saves a
[results ZIP](#what-is-in-the-results-zip) in `results/`. The terminal output,
ZIP filename, and summary identify the kernel that was tested. A ZIP is saved
for every completed check, whether it passed, failed, or was inconclusive.

After restoration is verified and the ZIP is safely saved, the tool removes
`bundle/`, including the downloaded images and temporary recovery files.
Only `kernel-test.py` and `results/` remain in the test folder. You can run
`--report` again to read the saved result, or run setup again to download
another check.

If cleanup is interrupted, run `--report` again to finish it. If restoration
fails, the tool keeps the recovery files; follow [Recovery](#recovery).
Do not delete or move the test folder before restoration is confirmed.

If the check fails or is inconclusive,
review the ZIP before attaching it to a
[compatibility issue](https://github.com/carmanspb/k2-unlocked/issues/new/choose).

## What is in the results ZIP?

| File | Contents |
| --- | --- |
| `summary.txt` | The tested kernel version, verdict, and checklist shown by the report command. |
| `result.json` | The kernel version, verdict, reason, and individual check results. |
| `startup.log`, `early-startup.log`, `device-tree-checkpoint.log` | Startup evidence recovered from the trial. A log is included when it was available. |
| `boot-state-before-restore.json` | The default and trial slots and the status of the one-time boot request before recovery. |
| `staging-diagnostics.json`, `recovery-timing.json` | Available staging checks and recovery timing. |


## Remove the test folder

If the check passed and `--report` confirmed restoration and finished cleanup,
you can delete the remaining test folder. Copy the results ZIP to your computer
first if you want to keep it.

Run this command in the printer's SSH session:

```sh
cd / && rm -rf -- /mnt/UDISK/k2-unlocked/kernel-test
```

This deletes the compatibility-check launcher and all saved results in that
folder. No compatibility-check files remain there after the command succeeds.
The parent `/mnt/UDISK/k2-unlocked/` stays in place because it may contain
firmware installation files. Do not remove that parent folder as part of this
cleanup.

Do not run the command while a check or recovery is pending. Older bundles
or unexpected files can stop automatic cleanup; keep them until restoration
is confirmed.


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
