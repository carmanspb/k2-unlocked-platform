# K2 kernel compatibility check

Use this reference to understand what the check tells you before trying
K2 Unlocked firmware. The check starts from loaded stock Creality firmware.
For the steps to run it, see the
[printer owner's guide](https://k2unlocked.org/kernel-compatibility.html).

## Release assets

| File | Purpose |
| --- | --- |
| `kernel-test.py` | The owner launcher for setup, start, and report. It verifies and installs the release files under `bundle/`. |
| `kernel-test.zip` | Contains the check tool and release manifest. A bundle eligible to boot the check includes the exact shared kernel, matching test filesystem, and supported stock boot profile. |
| `kernel-test.zip.sha256` | Contains the ZIP digest the launcher verifies before unpacking. |

See [Package the K2 kernel compatibility check](../development/compatibility-build.md)
for the build command and output paths.

## Why run the check?

The check lets you find boot or hardware compatibility problems before you
install K2 Unlocked firmware. It verifies whether the selected kernel starts
on your printer and completes the release's checks. A pass applies to that
kernel, printer, and set of checks. It does not qualify the installed Alpine
filesystem, permanent slot switching, or kexec handoff. See the
[validation routes](../development/kernel-validation.md#choose-the-validation-route)
for those separate checks.

## What the check verifies

| Stage | Evidence |
| --- | --- |
| Before reboot | The tool checks model and stock boot inputs, confirms the running slot matches the default boot slot, verifies the package, and reads back the staged payloads. |
| During startup | The bundled runtime checks the running kernel release, selected device tree, and expected read-only root filesystem. It records online CPU cores, visible memory, and a bounded kernel log. |
| Back on stock firmware | The report checks the original default boot slot, verifies restoration, saves the results ZIP, and then removes the recovery files and bundle. |

The runtime first checks the display's framebuffer and driver state, input
capabilities, SDIO Wi-Fi, storage, camera and startup logs. It saves these
automatic results before displaying five touchscreen targets in sequence for
up to five minutes. If framebuffer readback, panel initialization or compatible
touch input cannot be confirmed, the runtime skips the physical touch targets
and records the reason. A successful framebuffer readback does not verify
that the physical screen is visible. The report records how many registered.
An attempted tap that does not register indicates a touch input failure.
If you skip the targets, touch input remains inconclusive. The recorded
count cannot distinguish a skipped tap from an unregistered attempt, and
the optional tap check does not change the kernel verdict.

On kernels with a supported native buzzer, each successful target tap also
requests a short beep. The report records whether the buzzer was detected and
how many beep commands were delivered. This does not verify the physical sound
and does not affect the compatibility verdict. If a buzzer is unavailable, the
touch targets work as before.

The trial identifies SDIO Wi-Fi hardware and, for a recognized radio,
checks driver loading, binding, and registration of a down `wlan0` interface.
The check uses only matching radio firmware and board data from the same
printer's read-only stock root, in temporary RAM. It does not read saved
network credentials, activate the interface, scan, associate, or test
connectivity. Unsupported or absent radios, missing radio files, timeouts,
and failed driver initialization are reported separately; the remaining
compatibility checks continue. A registration pass does not qualify Wi-Fi
connection or reconnection.

The runtime retains the two most recent intermediate snapshots in the
existing reserved test-slot evidence area. A partially written snapshot does
not replace the other valid snapshot, and final results are saved separately.
The report uses the most recent valid evidence if the trial is interrupted.
The historical archive filenames `early-startup.log` and
`device-tree-checkpoint.log` contain the alternating snapshots;
`checkpoint-sequence` identifies the newer one.

The trial checks whether UDISK mounts read-only with journal replay
disabled. The report shows whether the storage check passed or failed.

The report also records each EHCI USB controller's physical device-tree
location, chamber-camera marker, root-hub bus, attached device inventory,
and configured interrupt threshold. The driver's selected boot threshold,
when recorded, is separate from the device-tree setting and global fallback.
The check does not read EHCI registers directly, so the live hardware value
is unverified. Interrupt counts and rates are observed during the existing
chamber-camera capture, covering all traffic on each controller rather than
only camera frames. Missing or ambiguous counters remain unverified; the
additional evidence does not change the compatibility verdict.

For familiar boot messages, see [Known boot warnings and rationale](../kernel/boot-warnings.md).
An accepted warning still requires the associated initialization or feature check.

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

A package without an enabled stock boot profile can be inspected without starting
a trial.

## What can still go wrong?

> [!WARNING]
> The check writes to the printer's storage and boots a kernel on real
> hardware. A failure can cause data loss, prevent the printer from booting,
> or damage hardware. If the bootloader consumed the one-time request and
> the stock boot path still works, a power cycle should start stock Creality.
> Follow the recovery guide if it does not return.

Keep the original test folder until restoration is verified. See
[Recover after the check](https://k2unlocked.org/kernel-compatibility.html#recovery) if the printer fails
to return or the report cannot finish.

## Result meanings

| Result | Meaning |
| --- | --- |
| Passed | The checks completed for this kernel and printer. |
| Failed | The tool recorded a fault or a result that disagreed with the expected boot. |
| Inconclusive | The tool could not gather enough reliable evidence. |


## Files kept after the check

Every completed check saves a results ZIP, including passed, failed, and
inconclusive results. The ZIP filename, `summary.txt`, and `result.json`
identify the tested kernel release.

After restoration is verified and the ZIP is safely saved, automatic cleanup
removes the bundle, downloaded images, recovery backups, and working state.
The test folder keeps only `kernel-test.py` and `results/`. The launcher can
read the saved report without downloading or running another check.

Interrupted cleanup resumes on the next launcher invocation. Incomplete recovery
and developer `--keep-staged` trials retain the bundle and backups. Unexpected
files stop bundle deletion rather than being removed. Older flat bundles are
not removed automatically.

After a passed check and confirmed restoration, you can remove the remaining
test folder using [Remove the test folder](https://k2unlocked.org/kernel-compatibility.html#optional-remove-the-test-folder).
Copy any reports you want to keep first. The shared parent folder and firmware
installation files are outside compatibility-check cleanup.
