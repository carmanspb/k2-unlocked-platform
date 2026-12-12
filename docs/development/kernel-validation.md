# Validate a kernel on hardware

Maintainers use this checklist to qualify one exact image and recovery route.
Obtain authorization for the physical trial before using the printer. This
checklist covers the Compatibility Check and Developer Boot base-image
validation. Validate full application readiness separately during distribution
firmware trials.

## Host checks

Run the [host tests](../../tests/README.md) and
[boot-image layout checks](boot-layout-validation.md) first. Record the
results separately from physical tests.

## Choose the validation route

| Route | What it establishes | What it does not establish |
| --- | --- | --- |
| Compatibility Check from stock | The exact shared kernel starts with the bundled read-only diagnostic filesystem and completes its checks; reporting verifies restoration of the inactive payloads | Installed Alpine startup, application readiness, permanent switching, or kexec handoff |
| Developer Boot with `--boot-once` | The matching kernel/base rootfs starts through the temporary normal-path handler while the saved default stays selected | Earlier normal-bootloader initialization or a successful permanent selection/reboot |
| Separately authorized permanent switch | The installed pair starts through the saved normal route and can switch back | Qualification of other models, board revisions, or untested devices |

See [Creality K2 Boot lifecycle and K2 Unlocked boot management](../architecture/boot-lifecycle.md)
for the routes and cleanup owners. Keep host, emulated, and physical evidence
separate; record actual run results in the PR or release record.

## Before a live trial

1. Confirm the printer model and record the boot image and root filesystem
   hashes, kernel release, and matching module archive hash.
2. Verify the printer is idle and heater targets are zero. Read the
   [recovery procedure](../user-guide/kernel-compatibility.md#recovery) and arrange physical
   access to power.
3. Identify the running slot, saved default, and inactive target from the
   printer's own labels and boot settings. The running slot must match the
   default before staging. Compatibility Check starts from stock Creality;
   Developer Boot also requires the legacy RTC arming interface. Preserve the
   original default pair, factory partition layout, and printer identity storage.
   Neither firmware is tied to a particular slot letter.
4. Verify that the inactive targets are unmounted and that the boot image and
   root filesystem fit their respective partitions. Verify staged readback
   against the expected payloads before arming the one-time boot.
5. Confirm that the image cannot start Klipper or other printer-control
   applications. Keep actuator interfaces disabled throughout the trial.

## Model-specific qualification

The shared image targets K2 Plus and K2 Pro. The compatibility bundle enables
trial profiles for both models. The manual A/B installer checks the factory
model, stock panel selector, package model, and reference slot geometry for
both models. Qualify physical startup separately for each supported model and
board revision. Record the model and stock boot inputs, and verify the route
for the exact candidate pair.
For release qualification, observe the candidate boot, consumption
of the temporary request, and return to the original firmware for each
model the release supports.

## K2 kernel compatibility check

Start the K2 kernel compatibility check from a root SSH session on the
printer while stock Creality firmware is running. Follow the
[compatibility procedure](../user-guide/kernel-compatibility.md) and record
its result, return to stock, and verified restoration. Its
result covers the checks in that bundle. The Platform base-image checks
below apply when the candidate includes the Alpine base.

Verify that the terminal report and saved ZIP identify the tested kernel release.
After confirmed restoration, check that automatic cleanup removes the bundle and
recovery files while preserving the launcher and results. A repeated `--report`
must read the saved result without another trial. Include interrupted-cleanup
recovery and preservation of unfinished recovery state in the host checks. See
[Cleanup after reporting](compatibility-build.md#cleanup-after-reporting) for the
file lifecycle and exceptions.

## Developer base-image boot

Use this checklist when validating the kernel with the Platform base image.
Use the [shared firmware installer](alpine-base.md#install-or-try-developer-boot)
with `--boot-once`. Unlike the kernel compatibility check, Developer Boot
replaces the inactive payloads without creating an inactive-slot backup.
Keep the configured default unchanged until the trial is accepted.
When Developer Boot's confirmation path runs, inspect `/run/k2-boot-once.json`
before rebooting. Confirm the root and effective init match, filesystem detection
uses the normal path, the saved default is unchanged, and handler cleanup
succeeded. `trial_confirmation_passed` covers those checks, not permanent startup
or all hardware. Standard assembled firmware's automatic cleanup service does
not create this report; inspect its service result and boot settings instead.

Record which checks passed, failed, or remain inconclusive. Record unavailable
hardware or evidence alongside the affected check.

| Area | Evidence |
| --- | --- |
| Boot | Verify the running kernel, model-specific device tree, and root filesystem. Review boot logs for kernel faults and repeated driver errors. Classify messages using [Known boot warnings and rationale](../kernel/boot-warnings.md), then verify the affected feature. |
| SSH | Verify Dropbear password login, the expected host key from trusted provisioning, the `/root` landing directory, and the shell shortcuts. |
| Storage | Verify mount sources and options, protection of the original slot, and access boundaries around stock settings and printer identity. |
| Persistent layout | Verify `.k2-unlocked` directories, ownership, and symlink targets. Resolve the shared G-code and timelapse links without modifying their contents. |
| Users and permissions | Verify that application accounts deny login, intended groups have the expected file and device permissions, and unrelated accounts cannot read private files. Inspect controller device permissions without opening the devices. |
| Dependencies | Check the prebuilt Python environments, imports, native-extension and shared-library loading, and required executable versions and paths, including `/usr/bin/taskset`. |
| Networking | Verify Wi-Fi association, DHCP lease, DNS resolution, routing, and bounded bidirectional transfers over SSH. |
| Ethernet | Record the controller, driver, and available link state. Test traffic only when a suitable peer is connected. |
| Service management | Verify OpenRC dependencies and base-service status. Confirm that only intended base services started. |
| Devices | Check enumeration of USB devices, the Cartographer serial interface, cameras, touchscreen and input devices, and the framebuffer. Leave printer controller ports closed. |
| System health | Record online CPU cores, frequency driver and governor, current clocks, visible memory and reservations, idle load, and available temperature and regulator readbacks. Check readings against board settings and review kernel logs for clock, regulator, and thermal errors. Software voltage readbacks do not establish physical electrical safety. |
| Runtime storage | Verify RAM-backed temporary files and logs, check log limits and rotation, and look for unexpected persistent writes. |
| Ports | Inventory listeners. Confirm that Klipper, Moonraker, camera, and Creality Bridge expose no application listeners. |

See the [firmware assembly layout](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/firmware-assembly-layout.md)
for installed paths and [application service integration](application-service-integration.md) for
application accounts and permissions.

## Camera streaming performance

Compare equal observation windows with the same camera format, resolution,
frame rate, viewer count, and printer workload. Record those settings with the
results. Check delivered video separately; driver frame counts alone do not
prove that viewers receive usable frames.

Run the [USB camera collector](../../kernel/validate/camera-usb-profile.py) on
the printer while its chamber camera is streaming:

```sh
python3 camera-usb-profile.py --seconds 30
```

The collector reads CPU accounting, USB interrupt and submission counters, and
UVC statistics. It requires Python 3 and an already mounted debugfs with readable
UVC statistics. It does not mount filesystems, open video devices, capture images,
or change services or settings. Its JSON output includes the running kernel and
EHCI interrupt threshold, without printer serial numbers, network credentials,
or account information. Save results outside Git.

UVC `packets` counts decoder payloads, rather than physical USB packets.
`empty` counts payloads containing no data beyond their UVC header. Header-only
payloads can carry timing or frame-boundary information; their presence alone
does not establish a protocol error. Compare their rate with USB submissions,
interrupts, CPU softirq time, frame rate, and UVC error counters.

Check the collector's CPU-accounting metadata before comparing CPU percentages.
Without high-resolution IRQ or virtual CPU accounting, periodic USB activity can
fall between scheduler ticks and be undercounted. Use independent sampling to
check CPU cost when changing interrupt coalescing; a low `/proc/stat` softirq
percentage does not prove that USB work disappeared. See the
[Linux CPU-load accounting documentation](https://docs.kernel.org/admin-guide/cpu-load.html).

Changing EHCI interrupt coalescing can affect other devices on that controller;
the existing `ehci_hcd.log2_irq_thresh` boot parameter applies to every EHCI
controller. A camera improvement must be checked alongside other attached USB
devices, including Cartographer. Moving IRQ work to another CPU does not by
itself demonstrate reduced total CPU cost. Kexec is a separate kernel handoff
that interrupts services and can fail; the collector does not invoke it.

## Return and restoration

Use the return procedure for the route under test. For the K2 kernel
compatibility check, reporting restores the backed-up inactive payloads.
For a separately authorized Developer Boot or assembled-firmware trial,
the newly installed inactive pair remains in place. Confirm the temporary
request was consumed and the configured default did not change. If the
owner accepts the trial, use [the slot switcher](../architecture/boot-lifecycle.md#manual-installation-and-slot-selection)
with `--slot A` or `--slot B` to select the tested slot. Then verify a normal
reboot into that pair, persistence of the selection, and switching back to the
other installed firmware. Obtain authorization for each physical route; do not
infer permanent-boot qualification from the one-time report.

The restoration evidence below applies to the Compatibility Check.

| Area | Evidence |
| --- | --- |
| Return | The temporary request is consumed. Stock firmware starts and the expected services return. |
| Restoration | Verify the original default boot selection and protected payloads. If the trial backed up inactive payloads for restoration, verify their restoration before deleting the backup. |
| Report | Logs are bounded. No startup evidence yields **Failed**. Partial evidence can yield **Inconclusive**. A successful read-only UDISK mount passes. Optional touchscreen taps do not affect the verdict. The report records a manual power cycle separately. |

## Record the result

Keep raw evidence, printer identity, and backups outside Git. Record the
verified model, image digest, trial route, and outcome in the relevant PR or
release record. Host and emulated results cover only the conditions they
exercise. Treat physical behavior as a separate qualification.
