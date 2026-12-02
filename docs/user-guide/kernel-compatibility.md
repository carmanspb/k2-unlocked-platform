# Check kernel compatibility with your printer

## Read the risks first

> [!CAUTION]
> **RUN THIS TEST AT YOUR OWN RISK. RECOVERY IS NOT ALWAYS GUARANTEED.**
>
> The test boots a different kernel on real hardware. A fault can cause data
> loss, leave the printer unable to boot or damage hardware. Read the
> [recovery instructions](../recovery/kernel-test.md) before continuing. Those
> steps may help you recover, but they cannot cover every failure.

### No warranty or obligation to repair

The tool, test images and instructions are provided "as is", without warranty,
to the extent permitted by applicable law. You accept the risks of running the
test, including damage to the printer, loss of data and recovery costs.

To the extent permitted by applicable law, the project's authors, contributors
and distributors are not liable for losses or damage arising from use of the
test and have no obligation to provide support, recovery, repairs, replacement
hardware or compensation, unless separately agreed in writing or required by
law. Reporting a problem does not create such an obligation.

### Steps we take to minimize risk and potential damage

We reduce the risk by keeping the normal boot selection unchanged, checking the
printer and package before starting, and backing up the inactive payloads used
by the trial. The kernel runs in memory after boot, but getting it there still
requires temporary writes to the inactive firmware slot. This is not a
memory-only test. The tool restores those writes when you collect the report.

The test sends no commands to move, home, probe, extrude or heat the printer.
It attempts to return to your original firmware automatically. A crash may
prevent that return, so you must be able to reach the printer's power switch.
A successful test covers the checks it completed; it cannot guarantee every
feature or prove electrical safety.

## Understand what the tool records

The tool records selected hardware and firmware information, test results and
your acceptance of the risk for this printer and kernel. **The report includes
your printer's full serial number and MAC address.** Review it before sharing.

It does not collect Wi-Fi passwords, Creality account details or tokens, SSH
credentials, or other personal account information. Recovery backups and private
setup files stay outside the issue archive.

## Download the test

Use a printer running a supported Creality stock firmware version. You do not
need to factory-reset for the compatibility check. If you reset the printer,
reconnect it to the network and enable root SSH access before continuing.

From your computer, connect to the printer over SSH using the
[Creality K2 SSH connection guide](https://bbraeu.github.io/Creality-Helper-Script-Wiki-K2/firmwares/ssh-connection/).
Once the printer's shell prompt appears, paste the command below **in that SSH
session**. The printer needs Internet access to GitHub.

This command is available once the Platform repository is public, the
installer update is merged, and a qualified kernel-test bundle is published.
It installs the newest published kernel-test bundle automatically.

```sh
python3 -c 'import urllib.request; exec(compile(urllib.request.urlopen("https://raw.githubusercontent.com/carmanspb/k2-unlocked-platform/bootstrap/base/compatibility-check/installer/install.py",timeout=60).read(131072),"kernel-test-install.py","exec"))'
```

Automatic selection includes published alpha and beta releases. The installer
chooses an exact tag and requires a boot workflow in its verified bundle.
To test a specific release, use the pinned command instead:

```sh
RELEASE='<RELEASE_TAG>'
python3 -c 'import sys,urllib.parse,urllib.request; exec(compile(urllib.request.urlopen("https://github.com/carmanspb/k2-unlocked-platform/releases/download/"+urllib.parse.quote(sys.argv[2],safe="")+"/kernel-test-install.py",timeout=60).read(131072),"kernel-test-install.py","exec"))' --release "$RELEASE"
```

This downloads the scripts and the image included in that release, checks the
files and prepares the test folder on stock Creality firmware. You do not need
to install ZIP tools or download dependencies separately. Keep the folder until
the final report confirms restoration.

> [!NOTE]
> The start command checks eligibility for your model and stock firmware.
> If it reports that the printer is unsupported, stop and keep the message for
> the project. A setup-only bundle cannot start a trial.

## Start the test

Finish any print, set heater targets to zero and let the printer cool. Keep it
idle and stay available until the test and recovery waiting period have ended.
Then run:

```sh
cd /mnt/UDISK/k2-unlocked/kernel-test && ./kernel-test --start
```

The tool checks the original firmware, printer and test bundle, then displays
the risks, safeguards and recovery waiting period. To authorize the trial,
type `I ACCEPT THE RISKS, INCLUDING POTENTIAL DAMAGE`. After you accept, it announces the backup, staging
and one-time reboot stages. The reboot closes your SSH connection.

Follow the screen prompts if the release includes a touch test. Tap each target
when asked. Otherwise, let the checks finish. The tool saves the results and
attempts to reboot into your original firmware as soon as it is done.

## Get the result

Once your original firmware returns, reconnect over SSH and run:

```sh
cd /mnt/UDISK/k2-unlocked/kernel-test && ./kernel-test --report
```

This restores the inactive payloads used by the test, verifies the restored
contents and original boot settings, then shows the result. A pass applies to
this kernel, printer and completed checks. If restoration cannot finish, keep
the test directory and backups and follow the recovery instructions.
Inconclusive means the tool could not gather enough evidence.

If the result is **failed** or **inconclusive**, the tool points to `issue.zip`.
To help improve the project, review the archive and attach it to a
[kernel compatibility report in K2 Unlocked](https://github.com/carmanspb/k2-unlocked/issues/new?template=bug_report.yml&title=Kernel%20compatibility%20test).
Remember that it includes your printer's serial number and MAC address. Keep
raw private logs and recovery backups out of the issue.

If SSH has not returned by the waiting period shown before the test, turn the
printer off, wait 10–15 seconds, then turn it on. It is expected to start your
original firmware. Reconnect and collect the report with:

```sh
cd /mnt/UDISK/k2-unlocked/kernel-test && ./kernel-test --report --manual-recovery
```

Using a power cycle means automatic return failed, even if some checks passed.
If the printer still will not start, or restoration cannot finish, keep the test
folder intact and follow the [recovery instructions](../recovery/kernel-test.md).
