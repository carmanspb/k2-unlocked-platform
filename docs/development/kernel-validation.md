# Validate a kernel on hardware

This guide qualifies a kernel and root filesystem pair for a particular boot
route and hardware model. It covers the Compatibility Check and Developer Boot
base image. Application readiness requires separate distribution-level validation.

## Host checks

Run the [host tests](../../tests/README.md) and
[boot-image layout checks](boot-layout-validation.md) first. Record the
results separately from physical tests.

## Stateful panel emulation gate

The shared-kernel audit runs the integrated Scribbler F012 TJC and F008 GC9503
panel and Goodix fixtures against each actual newly built image. When the full PR diff touches kernel
inputs or the audit harness, the existing required
`Verification` check waits for the kernel audit and fails if it is not successful.
Unrelated documentation and userland changes skip the heavy kernel audit.
Firmware checks use the latest reviewed Scribbler main in every channel and
record the resolved revision in the result. Scribbler develops fixtures on
its own development branch before promotion.
A guest writes five targets through the
Linux framebuffer and receives real input events from the emulated Goodix
controller. The emulated screen must show each target; driver registration
alone cannot pass. The gate uses stock-derived, independently frozen fixtures qualified against
the original owner-tested images.
It does not establish physical optical behavior, other panel variants, or
Wi-Fi registration and association. Keep the fixture static when investigating
regressions; update its evidence only with explicit owner approval.

## Choose the validation route

| Route | What it establishes | What it does not establish |
| --- | --- | --- |
| Compatibility Check from stock | The exact shared kernel starts with the bundled read-only diagnostic filesystem and completes its checks; reporting verifies restoration of the inactive payloads | Installed Alpine startup, application readiness, permanent switching, or kexec handoff |
| Developer Boot with `--boot-once` | The matching kernel/base rootfs starts through the temporary normal-path handler while the saved default stays selected | Earlier normal-bootloader initialization or a successful permanent selection/reboot |
| Permanent slot switch | The installed pair starts through the saved normal route and can switch back | Qualification of other models, board revisions, or untested devices |

See [Creality K2 Boot lifecycle and K2 Unlocked boot management](../architecture/boot-lifecycle.md)
for the routes and cleanup owners. Keep host, emulated, and physical evidence
separate; record actual run results in the PR or release record.

## Before a live trial

1. Confirm the printer model and record the boot image and root filesystem
   hashes, kernel release, and matching module archive hash.
2. Verify the printer is idle and heater targets are zero. Read the
   [recovery procedure](https://k2unlocked.org/kernel-compatibility.html#recovery) and arrange physical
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
[compatibility procedure](https://k2unlocked.org/kernel-compatibility.html) and record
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
| Devices | Check enumeration of USB devices, USB serial interfaces, cameras, touchscreen and input devices, and the framebuffer. Leave printer controller ports closed. |
| System health | Record online CPU cores, frequency driver and governor, current clocks, visible memory and reservations, idle load, and available temperature and regulator readbacks. Check readings against board settings and review kernel logs for clock, regulator, and thermal errors. Software voltage readbacks do not establish physical electrical safety. |
| Runtime storage | Verify RAM-backed temporary files and logs, check log limits and rotation, and look for unexpected persistent writes. |
| Ports | Inventory listeners. Confirm that Klipper, Moonraker, camera, and Creality Bridge expose no application listeners. |

See the [firmware assembly layout](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/firmware-assembly-layout.md)
for installed paths and [application service integration](application-service-integration.md) for
application accounts and permissions.

## Display colors

Use this procedure after changes to the display controller, panel driver,
device tree, clocks, reset sequence, or mixer routing. Arrange for someone at
the printer to inspect the physical screen before starting the trial.

1. Identify the exact running kernel and active panel profile. Compare the
   candidate with the baseline using the same framebuffer format, test image,
   and brightness.
2. Save the framebuffer before drawing a test pattern. Show red, green, blue,
   white, a mid-gray field, and stepped and smooth grayscale ramps. Inspect
   the physical screen for tinted grays, missing channels, banding, and flicker.
   Restore the original framebuffer afterward, or restart its owning interface.
3. Compare the physical result with a decoded framebuffer capture. Correct
   captured pixels with incorrect physical colors point to a fault after the
   framebuffer, but do not identify the failing component by themselves.
4. Inspect the normal touchscreen interface, including its white and gray
   areas. Do not compensate for a pipeline fault by changing interface colors.
5. Repeat warm boots and cold power cycles using the same candidate. Record
   the boot route and physical observation for each boot. A normal first boot
   does not exclude an intermittent initialization fault.

For a TCON routing change, verify that initialization and later display
activation preserve separate mixer outputs. See the
[display routing reference](../kernel/README.md#display-mixer-routing).
Keep register inspection bounded to documented addresses. Avoid broad register
or regmap dumps: reads of unused or clock-gated hardware can stall the system.

Separate physical observations from automated evidence. Device enumeration,
framebuffer captures, and successful driver binding cannot establish correct
panel colors. Record untested models and boot routes in the PR or release record.

## Hardware frame conversion

The converter is a separate V4L2 device, not a USB camera or the display.
See the [conversion reference](../kernel/README.md#hardware-camera-frame-conversion)
for formats, buffer ownership and resource selection.

Build the synthetic test on a development host:

```sh
arm-linux-gnueabihf-gcc -O2 -static -Wall -Wextra -Werror \
  kernel/validate/g2d-convert.c -o work/g2d-convert
```

In an authorized temporary boot, load `k2-g2d` and find the video node whose
sysfs name is `k2-g2d`. Copy the test to a RAM workspace and run it against
that node, substituting its actual device number:

```sh
/run/g2d-convert /dev/videoN 709
/run/g2d-convert /dev/videoN 601
K2_G2D_FULL=1 K2_G2D_GRAY=1 /run/g2d-convert /dev/videoN 709
K2_G2D_FULL=1 K2_G2D_GRAY=1 K2_G2D_DARK=1 /run/g2d-convert /dev/videoN 709
```

The test refuses devices with another driver identity. It submits an 80×32
NV12 pattern containing black, white and RGB primaries, checks output samples
and exits with failure on a timeout, buffer error or unexpected pixel values.
It does not open a camera, write the framebuffer or communicate with printer
controllers. Keep logs outside Git.

A successful module probe alone proves only driver registration. Before
accepting camera integration, repeat conversions, verify full-range input and
padded strides, exercise DMA-BUF import from the decoder, and compare CPU and
memory under concurrent decoding. Confirm G2D clocks are disabled after the
last client closes. Test Plus and Pro physically; matching device trees do
not establish hardware results for an untested model.

## Camera streaming performance

Use this procedure when changing USB interrupt coalescing, camera transfer
handling, or IRQ placement. See [USB interrupt coalescing](../kernel/README.md#usb-interrupt-coalescing)
for the configuration and source locations.

### Prepare a comparison

Use the same workload and observation duration for the baseline and candidate.
Keep the camera format, resolution, frame rate, viewer count, and CPU affinity
unchanged. Include both idle and streaming conditions. Identify the camera's
USB controller and the other devices attached to it; controller-wide tuning
changes their completion-notification latency as well.

Record the kernel and module artifact identities with the measurements.
Keep run results in the PR or release record and raw captures outside Git.

### Collect counters

The [USB camera collector](../../kernel/validate/camera-usb-profile.py) reads
counters while another application owns the stream:

```sh
python3 camera-usb-profile.py --seconds 30
```

It requires Python 3, one high-speed UVC camera directly on port 1 of
`4101000.usb`, and an already mounted debugfs with one readable UVC statistics
file for that device. The collector discovers the device's current bus and
address rather than assuming a fixed USB path. It does not open the stream,
mount filesystems, or change configuration. An unavailable or ambiguous input
is an error; it is not a zero measurement.

Record the reported camera ID and revision alongside the board revision.
On Plus use 1920×1080 H.264 and on Pro use 1280×720 H.264, both at 15 FPS.
Check the kernel log for `K2 chamber bulk capture` or `K2 chamber capture`
when the stream starts. Compare frames, errors, CPU and interrupts with the
same workload on the previous kernel. The controller counter includes all
its traffic. Verify that opening the nozzle stream or using the USB probe
does not trigger a chamber batching message. A firmware default USB ID
alone does not establish which camera shipped on a board.

### Interpret the measurements

| Measurement | Meaning and verification |
| --- | --- |
| EHCI IRQ rate | Completion-notification frequency. A reduction alone does not establish less CPU work. |
| URB submission rate | Host transfer requests submitted to the camera. Compare with delivered video to distinguish batching from stalled transfers. |
| Per-core busy and softirq percentages | CPU cost from tick counters. Check the output's accounting metadata; periodic work may be undercounted without IRQ-time or virtual CPU accounting. |
| UVC frames and error counters | Driver-side progress and errors. Verify decoded frames, gaps, corruption, and viewing latency separately at the receiving application. |
| UVC `packets` and `empty` | Decoder payloads and header-only payloads, not physical USB packet counts. Header-only payloads can carry timing or frame-boundary information. |

Use independent CPU profiling when tick accounting cannot resolve periodic
work. Compare total work across all cores as well as per-core distribution;
moving IRQ work between cores can redistribute cost without reducing it.
See [Linux CPU-load accounting](https://docs.kernel.org/admin-guide/cpu-load.html).

### Evaluate a change

A useful change reduces measured CPU cost while preserving delivered frame
rate, acceptable viewing latency, and stable memory use. Check sustained
streaming and repeated stream opens. Investigate frame gaps, increasing error
counters, or stalled submissions before accepting lower interrupt rates.

For other attached USB devices, evaluate their own protocol requirements:
request/response latency and jitter, retransmissions, data continuity, and
reconnect behavior. Use the actual controller topology to determine which
devices are affected. Frame rate alone does not determine an appropriate
controller-wide interrupt interval.

For the chamber-only threshold, verify the boot log reports 64 microframes
(8000 µs) at `4101000.usb` and 1 microframe (125 µs) at `4200000.usb`.
On each supported board, confirm the chamber camera is connected to the
marked controller and the USB probe and nozzle camera to the regular one.
Compare baseline and candidate chamber IRQ rate and decoded frame delivery
while simultaneously exercising ordinary probe traffic (including a mesh
scan with Cartographer when installed), and the nozzle stream when present.
Check for USB/probe timeouts, communication errors and disconnects. After
stopping the active operations, verify normal external USB reconnect and
repeated camera stream opens. Record physical results separately from
emulated USB enumeration and kernel initialization.

## Return and restoration

Use the return procedure for the route under test. For the K2 kernel
compatibility check, reporting restores the backed-up inactive payloads.
For a Developer Boot or assembled-firmware trial,
the newly installed inactive pair remains in place. Confirm the temporary
request was consumed and the configured default did not change. After qualifying the one-time boot, use [the slot switcher](../architecture/boot-lifecycle.md#manual-installation-and-slot-selection)
with `--slot A` or `--slot B` to select the tested slot. Then verify a normal
reboot into that pair, persistence of the selection, and switching back to the
other installed firmware. Qualify each boot route separately; a one-time report does not verify
permanent boot.

The restoration evidence below applies to the Compatibility Check.

| Area | Evidence |
| --- | --- |
| Return | The temporary request is consumed. Stock firmware starts and the expected services return. |
| Restoration | Verify the original default boot selection and protected payloads. If the trial backed up inactive payloads for restoration, verify their restoration before deleting the backup. |
| Report | Logs are bounded. A confirmed required-check failure yields **Failed**; missing or unverified startup, storage, camera, display, physical touch or required Wi-Fi evidence yields **Inconclusive**. **Passed** requires all applicable checks to pass. Wi-Fi absence is **Not applicable** only when a complete pre-trial stock inventory and the trial both show no radio. All independent probes continue after an individual failure. The final verdict is saved after stock comparison, and the terminal and ZIP use that same result. The report records a manual power cycle separately. |

## Record the result

Keep raw evidence, printer identity, and backups outside Git. Record the
verified model, image digest, trial route, and outcome in the relevant PR or
release record. Host and emulated results cover only the conditions they
exercise. Treat physical behavior as a separate qualification.
