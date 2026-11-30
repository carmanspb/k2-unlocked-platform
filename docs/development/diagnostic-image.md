# Initial diagnostic image

The read-only [watchdog registration and restart audit](watchdog-restart.md) adds reset-path evidence without arming the watchdog or changing restart behavior.

For the SSH-only user workflow, see [kernel-test](../../tools/kernel-test/README.md). Its explicit `--kernel-test` image mode skips USB and shared-userdata logging, saves independent early/final B-tail checkpoints, and attempts a timed kernel restart. The remaining sections describe the lower-level development mode unless stated otherwise. The opt-in [peripheral batch](peripheral-diagnostics.md) adds guarded display, evdev/uinput and UVC checks.

The diagnostic profile builds a K2 Plus or Pro kernel with a small userspace
for saving boot evidence. By default it does not test display, Wi-Fi or camera
operation; optional stages are described below. It never tests printing,
motion or heating. Base K2 is outside its scope. Model build support does not
qualify installation or recovery; follow the
[model-specific validation requirements](kernel-validation.md#model-specific-qualification).

First validate logging with the [stock-kernel control](stock-diagnostics.md). Diagnostic init reports the running kernel release before USB setup and storage probing, so identity does not depend on retaining the kernel's initial banner.

Set and export `PRIVATE_TRIAL_DIR` to a mode-0700 directory outside every Git checkout for commands that use it. Keep identity-bearing images, firmware inputs and raw evidence there.

## Local boot logs

The diagnostic kernel needs no network connection or login to save logs. Its init process mounts the internal eMMC partition named `UDISK`, creates a private run folder and starts the logger before optional networking. After a qualified one-time trial and power-cycle return to stock, use **stock Wi-Fi and SSH** to read:

```text
/mnt/UDISK/k2-unlocked-diagnostics/boot-01/kernel.log
/mnt/UDISK/k2-unlocked-diagnostics/boot-01/progress.log
/mnt/UDISK/k2-unlocked-diagnostics/boot-01/startup.log
```

Each run uses the next unused `boot-01` through `boot-16` directory. `kernel.log` starts with the oldest retained kernel ring-buffer messages and follows new messages. `startup.log` captures init output and stderr from before device mounts, including storage discovery and mount failures. Once persistence is ready, the logger backfills the RAM log and appends only new bytes. It stays outside the HTTP report. `progress.log` contains userspace milestones, the kernel version and basic driver inventory. The kernel reserves a 1 MiB ring buffer. Earlier messages can still be overwritten before storage becomes available.

The image also enables USB0 in peripheral mode and configures a generic serial gadget before storage preparation. It repeatedly sends bounded startup and kernel snapshots over `/dev/ttyGS0`; it has no command receiver or login shell. Snapshots have `K2-USB-DIAGNOSTIC-BEGIN` and `K2-USB-DIAGNOSTIC-END` markers, with `STARTUP` and `KERNEL` sections. Startup output is limited to 128 KiB per snapshot, and kernel output to 1 MiB. After collection, up to 32 KiB of hardware inventory is appended to the startup log, so it reaches USB even when network or shared-storage reporting is unavailable. The inventory reads bound drivers on platform, SDIO, USB, MDIO, I²C and SPI buses, online CPUs, the selected clock source, SDIO vendor/product/class IDs, partition read-only flags and network interface names. It excludes serial numbers, MAC/IP addresses, NVMEM contents and generic device metadata. USB role-action attributes are never read. Missing optional status files do not stop startup. Unavailable or disconnected USB does not block PID 1 or storage logging.

The development gadget uses the conventional Linux serial-gadget IDs `0525:a4a6` and the fixed, non-identifying serial `k2-diagnostic`. These are diagnostic development settings, not a production USB identity allocation. A Linux host can use its generic `usbserial` driver with this VID/PID registered through the generic driver's `new_id` control. Capture the resulting `ttyUSB` device with raw terminal settings and retain raw logs privately. Do not select devices by an assumed tty number; verify the diagnostic VID/PID and product first. Remove the temporary dynamic ID after testing.

Stock ADB on the mainboard service connector establishes Linux/userspace connectivity, not an early boot console. USB diagnostics can reveal init and storage failures only after the kernel USB controller and gadget have started. Verify that power-cycling with the USB cable attached actually restarts the board before relying on it for rollback.

No Ethernet cable is required for this workflow. The diagnostic image itself does not connect to Wi-Fi. An optional wired HTTP server on port 8080 serves a basic RAM report; it never serves the persistent directory or raw kernel output.

## Storage boundaries and limits

- The logger accepts exactly one `UDISK` partition on internal MMC. QEMU's ARM `virt` machine permits a virtio fixture disk for offline tests. There is no hardware boot-argument override for another device.
- Other partitions are marked read-only for that boot and checked with `BLKROGET`. No boot slots or root filesystems are mounted. The logger accesses only its own directory within UDISK; it does not inspect existing user or account files. These are software safeguards, not an isolation boundary against privileged code.
- The UDISK block device is read-only during inspection, and the initial read-only ext4 mount disables journal replay. The logger refuses an unclean filesystem, insufficient free space (128 MiB minimum), ambiguous storage or an unsafe existing logging directory. It never formats, repairs, resizes or falls back to another partition. Diagnostics continue in RAM if persistence fails.
- Writes use the existing UDISK filesystem, under a root-owned mode-0700 directory. Log files are mode 0600; symlinks and hard-linked files are refused. Existing runs are never overwritten or deleted. Each run allows 8 MiB of kernel output and 128 KiB each of progress and startup output. Archive/remove old runs from stock before exceeding sixteen trials.
- File writes use `O_DSYNC`; newly created directory entries are flushed. Ext4 still updates shared filesystem metadata and its journal. A power loss can lose the last messages or require stock journal recovery; dedicated log files do not provide a separate partition or guarantee against filesystem damage.

If storage is never safely writable, startup errors remain only in RAM and are lost on power-off. A failure before the logger starts can leave **no persistent log**. A panic can stop logging before its final stack trace is saved. Missing logs establish that durable reporting was not reached, not the cause of failure. Raw logs may contain printer identity or account-related messages; keep them private and redact before sharing.

## Hardware boundaries

CPU frequency control, the K2 CPU-bin driver, adjustable regulator drivers, display, media and sound are disabled. PWM is disabled by default; the explicit controller-only stage below permits only its restricted driver. The debug UART remains enabled; printer MCU UARTs are disabled in the compiled device tree. MMC and ext4 support are enabled for logging.

The touchscreen stage enables I²C core, `I2C_MV64XXX` and the Goodix driver for the declared GT911 client at address `0x14` on controller `0x02502c00`, using PE16/PE17. Controller initialization uses clock/reset operations and register writes, including STOP. Goodix probe may reset the touch controller through PE14/PE15, read its ID/configuration and acknowledge touch interrupts. These are non-actuating driver initialization operations, not purely read-only hardware access. No generic bus scan is requested. I²C HID, SMBus mouse paths, I²C userspace access, mux drivers and userspace input-event access remain disabled.

The image checker permits only the audited Goodix touch driver and checks its address, GPIO provider, PE14 reset, PE15 IRQ and unswitched fixed 3.3 V supplies. It rejects `firmware-name` and `goodix,config-name` on the touch node. The exact initramfs recipe includes no Goodix firmware/configuration payload. In the pinned driver, absence of `firmware-name` bypasses firmware upload; an absent optional configuration file uses the controller's existing configuration. There is no suspend/resume or configuration-update test in this stage.

The bounded inventory reports adapter names and the declared `0x14` client's driver-bound state using allowlisted sysfs attributes. A declared, unbound client is device-tree evidence, not proof that the touch controller responded. Driver/input-device registration establishes initialization only; touch coordinates, orientation, interaction and display integration require separate qualification. No printer application or event-driven printer control runs in the diagnostic.

Built-in boot arguments preserve unused firmware clocks, power domains and regulators. Driver initialization still accesses real hardware; these restrictions do not establish compatibility. The initramfs contains a static BusyBox, a static bounded logger and three scripts. Built-in and image boot arguments select `/init` for diagnostic userspace and set `init=/k2-diagnostic-no-fallback`. If diagnostic init cannot execute, the explicit missing fallback makes Linux stop rather than launch its default init or shell. It has no printer application, updater, printer-controller firmware, SSH server, credentials or network command interface.

The diagnostic profile explicitly enables NVMEM and the read-only D1 SID provider for internal consumers such as network identity and thermal calibration. The userspace NVMEM interface and CPU frequency/voltage control stay disabled. PWM consumers stay disabled. The D1 SID driver supplies reads only; it does not program the identity fuses.

The SoC-temperature stage enables the mainline D1 THS driver and thermal framework. Probe enables the sensor, reads its SID calibration cell and applies calibration to volatile sensor registers; it does not modify fuses or printer calibration files. CPU/devfreq cooling controls, thermal emulation, CPU frequency control and PWM remain disabled. The existing device-tree critical shutdown trip is retained: no stress test or trip-triggering test is performed. An implausible reading or shutdown is a failed diagnostic, not permission to remove thermal protection.

A background reporter reads only the `cpu-thermal` zone's type and temperature, taking four observations five seconds apart. It writes no thermal policy, mode, trip, emulation or cooling attributes and does not access raw calibration data. Samples go to the private startup/USB log. Missing or malformed samples are reported as unavailable; bounded numeric output still needs a plausibility check. Compare with stock at idle, without claiming absolute sensor accuracy from sequential readings.

Check the reporter under ARM BusyBox before a trial:

```sh
python3 tools/kernel-test/host/smoke-thermal-report.py \
  --userspace "$PRIVATE_TRIAL_DIR/userspace/artifacts" \
  --qemu qemu-arm --output "$PRIVATE_TRIAL_DIR/arm-thermal-report.json"
```

This uses synthetic sysfs and skipped delays to check positive/negative readings, missing or malformed data, unrelated-zone exclusion, output bounds and unchanged fixture settings. It does not exercise a real sensor or thermal trip.

### Backlight PWM controller-only stage

Add `--backlight-pwm-controller` to a K2 Plus diagnostic kernel build to enable PWM core, the K2 driver and `K2_PWM_BACKLIGHT_ONLY`. Other models and the standard profile reject this option. The builder disables both `/backlight` and `/regulator-vdd-cpu`; no PWM consumer or brightness test runs in this stage. PWM userspace/debug interfaces, other PWM drivers and adjustable regulators remain forbidden.

The restriction permits only channel 5, refuses other-channel requests/reads/applies and requires an already deasserted reset. Probe enables its clocks, checks reset status and registers the provider; it does not deassert the controller reset. These framework operations are not purely read-only. Image checks require PF6's `pwm5` mux, the fixed 24 MHz source, the audited bus-clock/reset references and stock's unswitched 1.8 V PF I/O supply. This I/O supply is separate from the backlight power supply. The CPU regulator uses channel 7 and stays unavailable to this diagnostic stage.

Audit the exact packaged kernel before any guarded B-only trial:

```sh
python3 tools/kernel-test/host/audit-pwm-controller.py \
  --vmlinux "$PRIVATE_TRIAL_DIR/kernel/build/vmlinux" \
  --image "$PRIVATE_TRIAL_DIR/pwm-controller-image" \
  --source "$PRIVATE_TRIAL_DIR/kernel/linux-6.18.66" \
  --output "$PRIVATE_TRIAL_DIR/pwm-controller-audit.json"
```

This requires Unicorn and ARM GNU binutils. The tool checks source fingerprints, restricted configuration and tree wiring, binds the ELF to the packaged zImage through the RTC audit, and runs 29 denied-channel cases, 16 channel-5 cases and 11 probe paths against linked kernel functions. It also checks the registered callback table and the RTC recovery-storage safeguards. Use a fresh output path and keep the result private with the identity-bearing image.

Clock rates/enabling, math, allocation, locks, barriers, reset status and registration are modeled. Full clock/reset/pinctrl framework effects, concurrency and physical behavior are not emulated. Keep the display consumer disabled until controller initialization and stock restoration are qualified.

### RTC time reads and recovery storage

The RTC stage enables only the sun6i RTC driver and its sysfs interface. RTC NVMEM support, hardware/system clock synchronization, RTC ioctl/proc interfaces and other RTC drivers are disabled. Global NVMEM/SID support remains enabled for existing read-only consumers. The disabled RTC NVMEM path leaves its general-purpose storage provider unavailable, including the one-shot recovery word at register offset `0x118`.

Probe still initializes alarm and clock registers; this is not a purely read-only hardware operation. Record the stock time/alarm baseline and require an empty, readable wake-alarm attribute before a trial. The diagnostic requests no clock or alarm setting, suspend/resume or wake-up test. It reads only the matched RTC's `name` and `since_epoch`, taking four bounded samples five seconds apart. Sysfs still contains alarm controls; the reporter never writes them. Compare counter progression and stock return without assuming that registration proves timekeeping accuracy or battery retention.

The K2 Plus stock kernel uses a different day-counter convention from the mainline R329 fallback: its `allwinner,sun8iw20-rtc` match selects a 2020 start year, with counter value 1 representing January 1. Mainline interprets the same counter from the Unix epoch, causing a roughly 50-year date error. Any compatibility change must translate the value in software and preserve the physical counter and recovery storage; changing the printer clock to accommodate the driver would break stock compatibility.

The board-support patch applies this convention only to the `creality,k2plus` machine identity. It adjusts time reads, time/alarm encoding and the advertised date range, and rejects an invalid zero counter. The advertised range matches stock: 2020-01-01 through 2198-12-31. Other boards retain their existing epoch. The compiled-probe audit models both board-match outcomes and checks the resulting flags; this does not replace hardware validation. Use the [hardware validation procedure](kernel-validation.md) to check epoch compatibility and counter progression; assess absolute accuracy and real setters separately.

RTC compatibility changes translate counter values in software; they must not rewrite the clock to fit the driver. Stock can synchronize system and RTC time during normal operation and shutdown. Compare both clock domains and account for synchronization before interpreting a preservation difference. Absolute accuracy, retention and real setters require separate qualification.

Run the pinned-source and compiled-probe audit before staging:

```sh
python3 tools/kernel-test/host/audit-rtc-probe.py \
  --vmlinux "$PRIVATE_TRIAL_DIR/kernel/build/vmlinux" \
  --zimage "$PRIVATE_TRIAL_DIR/rtc-image/zImage" \
  --source "$PRIVATE_TRIAL_DIR/kernel/linux-6.18.66" \
  --output "$PRIVATE_TRIAL_DIR/rtc-probe-audit.json"
python3 tools/kernel-test/host/smoke-rtc-report.py \
  --userspace "$PRIVATE_TRIAL_DIR/userspace/artifacts" \
  --qemu qemu-arm --output "$PRIVATE_TRIAL_DIR/arm-rtc-report.json"
```

The probe audit requires Unicorn and ARM GNU binutils. It binds the ELF to the candidate zImage, checks source fingerprints and disabled interfaces, and traces the actual compiled probe through modeled success and error paths. The model refuses writes to the general-purpose register window and checks a sentinel there. A separate compiled time/alarm trace checks both epochs, invalid zero reads, leap/year/century boundaries and upper counter values using stable synthetic registers. It verifies reciprocal time/alarm encoding without exercising real clock setters. Barriers, spinlocks and sleep are modeled; busy/timeouts and RTC core range enforcement are outside this trace. Allocation, IRQ, barrier, clock/CCU and registration services are modeled; their complete hardware effects are not emulated. The pinned clock-driver register definitions and RTC class/read paths require separate source review. This software evidence does not establish hardware compatibility.

The reporter check uses actual ARM BusyBox with synthetic sysfs, skipped delays and protected-state fixtures. Keep its result and raw clock/probe evidence private with the image, then use the existing guarded B-only trial, bounded USB capture and scheduled cold restoration.

The diagnostic profile includes `cfg80211` and the mainline Broadcom SDIO driver for the detected Broadcom SDIO device. USB/PCIe wireless support and hardware crypto acceleration stay disabled. Probe initializes the wireless chip's volatile clock/core state; a missing required firmware file sends its callback to cleanup before the RAM-download routine. By default, the initramfs contains no wireless firmware, NVRAM calibration or regulatory database, and userspace firmware-loader fallback is disabled. This stage can establish chip access and requested filenames, not Wi-Fi connectivity. The separate [private wireless initialization guide](wireless-diagnostics.md) accepts explicitly supplied same-printer inputs and preserves the observed stock MAC. Firmware compatibility, calibration and regulatory data need separate qualification. [Linux Wireless firmware guidance](https://wireless.docs.kernel.org/en/latest/en/users/drivers/brcm80211.html#firmware-installation-1) requires an SDIO NVRAM file appropriate to the system; another board's file is not compatibility evidence for K2.

## Build inputs

Use the toolchain and kernel archive described in the [kernel build guide](kernel-build.md). BusyBox uses the [official 1.37.0 source archive](https://busybox.net/downloads/busybox-1.37.0.tar.bz2), SHA-256 `3311dff32e746499f4df0d5df04d7eb396382d7e108bb9250e7b519b837043a4`. The source builds are separate from image assembly so their manifests can also accompany component releases. The builder requires static linking and `FEATURE_FANCY_HEAD`, which provides the byte limits used by inventory collection; merely enabling the `head` applet does not provide `-c`.

From the repository root:

```sh
python3 tools/kernel-test/host/build-diagnostic-userspace.py \
  --archive work/downloads/busybox-1.37.0.tar.bz2 \
  --output work/diagnostic/userspace
python3 scripts/build/build-kernel.py --profile diagnostic --model k2-plus \
  --initramfs work/diagnostic/userspace/artifacts/initramfs.cpio \
  --source-archive work/downloads/linux-6.18.66.tar.xz \
  --output work/diagnostic/kernel
python3 tools/kernel-test/host/prepare-diagnostic.py --model k2-plus \
  --kernel work/diagnostic/kernel/artifacts/k2-plus/diagnostic \
  --userspace work/diagnostic/userspace/artifacts \
  --output work/diagnostic/image
```

The two build commands accept `--reuse` for their own build caches. Image preparation requires a fresh output directory. For Pro, select `k2-pro` in both the kernel build and preparation commands.

Assembly verifies the embedded configuration, hardware restrictions, boot arguments, model, UART properties, artifact hashes and static ARM userspace. It creates a deterministic root-owned initramfs embedded in the kernel and a 16 MiB Android boot-v2 image. The header is 1660 bytes; the separate bootloader tree has fixup space and uses `0x42800000`, below the boot-image input at `0x43000000`. Re-run the [boot-layout checks](boot-layout-validation.md) for each changed payload. Follow the [hardware acceptance criteria](kernel-validation.md#acceptance-criteria) for each target board/profile. Android-header SHA-1 and manifest SHA-256 checks establish consistency, not release authenticity.

USB reporting requires the resolved configuration to retain `USB_MUSB_SUNXI` and `PHY_SUN4I_USB`, together with `POWER_SUPPLY`, `EXTCON` and `NOP_USB_XCEIV`. Kconfig drops requested drivers when dependencies are missing. Both the kernel builder and image assembler check the resolved settings; entries in the input defconfig alone do not establish that a driver was compiled.

The diagnostic tree dedicates USB0 to the PC connection: MUSB runs in peripheral mode, its EHCI/OHCI companions are disabled, and the PHY has no host VBUS supply. The USB0 VBUS regulator node is also disabled. Assembly rejects a tree that permits those host paths. USB1 retains its separate controller configuration.

For USB-independent early snapshots, see [diagnostic B-tail logging](../architecture/slot-log.md). It is opt-in and requires a separately qualified stock control; it does not relax shared-storage safeguards.

`boot.img` is a kernel-slot artifact, **not a Creality OTA or USB programming image**. None of these scripts connects to a printer, modifies its boot environment or flashes storage. Do not pass it to a vendor updater.

## Offline validation

Run the regression suite and offline ARM VM tests. The init fixture tests simulate delayed/unavailable storage without real mounts; the ARM VM checks actual filesystem writes, startup backfill without duplicated prefixes, abrupt power loss and HTTP isolation:

```sh
python3 -m unittest discover -s tests -v
python3 tools/kernel-test/host/smoke-init-failure.py --image work/diagnostic/image --qemu qemu-system-arm --log work/diagnostic/init-failure.log
python3 tools/kernel-test/host/smoke-persistent.py --image work/diagnostic/image \
  --qemu qemu-system-arm --output work/diagnostic/persistent-test
python3 tools/kernel-test/host/smoke-diagnostic.py --image work/diagnostic/image \
  --qemu qemu-system-arm --log work/diagnostic/qemu.log
```

The diskless init-failure test overlays `/init` with a script whose interpreter is missing. It requires the explicit fallback panic, proving that failed diagnostic exec does not proceed to Linux's default init/shell search. This negative overlay is never part of a hardware image.

The persistent test creates a disposable GPT disk with a protected boot partition and a UDISK ext4 partition. It boots with **no network interface**, waits for saved milestones, kills QEMU without unmounting, replays the disposable filesystem journal and extracts the logs. It checks early kernel messages, userspace milestones, the protected partition's read-only flag and unchanged protected bytes. Host tools `sfdisk`, `mkfs.ext4`, `e2fsck` and `debugfs` operate only on newly created fixture files. No host filesystem mount or printer access is used. Add `--case wrong-label`, `--case dirty`, `--case symlink` or `--case full` with a fresh output directory to check refusal and RAM fallback. The first three also verify that the rejected filesystem bytes remain unchanged.

The separate HTTP smoke test runs without disks, checks RAM fallback, DHCP and the report endpoint, and rejects requests outside its report directory. Add `--unavailable-console` to verify that failed console writes cannot stop diagnostic startup. The port binds only to loopback. Neither VM test emulates T113 hardware, the K2 device tree, Creality's bootloader or Android-image handoff.

The standard kernel profile retains its panel, PWM and CPU-bin drivers. Use diagnostic switches to isolate the drivers covered by each validation plan.

## Hardware-trial procedure

For optional live reporting over Ethernet, fetch these printer HTTP paths on port 8080: `/kernel.txt`, `/inventory.txt` and `/progress.log`. They contain the kernel version, model, bound drivers and startup milestones. There is no shell or control endpoint. The DHCP script configures only the local interface; it installs no default route or DNS configuration.

A hardware trial requires separate authorization and a board/firmware-qualified one-time boot path, verified backups, a known working stock kernel and recovery access. On the qualified K2 Plus layout, stock `bootA`/`rootfsA` must remain the normal default throughout every test. Never write either partition or change the persistent normal boot command or slot selectors away from A. Use only the verified one-time slot-B path; return to A must not depend on candidate cleanup code. Restore original inactive-slot contents and temporary alternate-handler settings after a trial, then verify the defaults again. Establish image memory placement and device-tree handoff before staging a candidate. A successful VM boot does not satisfy those checks.

Require diagnostic startup, bounded log retrieval and verified return to the original firmware. Record automatic return separately from any power-cycle fallback. Neither this image nor a successful return to stock proves that all hardware is compatible or that incorrect electrical behavior cannot cause damage. Test compatible driver changes in guarded batches after the initial boot is qualified.

## Device-tree handoff

The default `appended` layout appends the policy-checked DTB at the zImage header's declared end. The Android DTB section supplies a separate copy with 8 KiB of fixup space. Both copies retain the same hardware restrictions. An unrestricted tree must never substitute for either copy.

The optional `--device-tree bootloader` layout requires the qualified trial handler to select the packaged control FDT in RAM before `bootm`. A working-tree selection alone is insufficient. Calculate its location from the packaged header, payload length and page alignment. This does not authorize persistent bootloader or normal-slot changes.

The [stock-address regression](boot-layout-validation.md) checks decompression, entry mode and reserved-memory preservation in emulation. Emulation does not qualify the secure monitor, electrical behavior, reset path or real printer compatibility.
