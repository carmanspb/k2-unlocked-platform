# K2 kernel

Use this reference to identify the kernel build artifacts and understand how the kernel boots
on K2 Plus, K2 Pro and base K2. On [supported base K2 configurations](../development/installation-files.md#stock-firmware-requirements),
the compatibility check can boot the test kernel once. The trial uses the inactive
slot and keeps the default slot unchanged. Run `--report` after returning to stock
to restore the inactive slot. Installation remains blocked on all base K2 printers.

## Kernel build artifacts

With the output directory used in the [build guide](../development/kernel-build.md),
the shared builder writes these files to `kernel/artifacts/<kernel-release>/`.

| File | Contents and use |
| --- | --- |
| `KERNEL_RELEASE.img` | The shared Android v2 boot image. It contains the compressed ARM kernel and the K2 Plus, K2 Pro and base K2 device trees, within the 16 MiB boot slot. Use this image for firmware assembly and the K2 kernel compatibility check. |
| `modules.tar` | The matching loadable drivers and module metadata. Firmware assembly installs them under `/lib/modules/KERNEL_RELEASE/`. |
| `kernel.config` | The resolved Linux configuration used to compile this kernel. |
| `manifest.json` | Build identity and SHA-256 digests for verifying the boot image and matching modules. |

`KERNEL_RELEASE` follows `LINUX_VERSION-k2unlocked-KERNEL_VERSION`, with
the K2 version suffix selected by semantic versioning. For example, Linux
`6.18.66` and K2 kernel version `1.0.1` produce
`6.18.66-k2unlocked-1.0.1.img`.

Compare the image SHA-256 with the firmware assembly manifest to confirm its identity. See the
[build identity reference](../architecture/build-versioning.md).

## Board selection

K2 Pro and K2 share the CR0CN200400C10 board and DSI panel IDs. The ARM
decompressor selects the [K2 tree](../../kernel/dts/k2.dts) when the incoming
tree identifies `creality,k2` or the boot arguments include the exact token
`k2_compat_model=k2`. Scribbler supplies that token for F021. A panel name
alone cannot distinguish K2 from K2 Pro.

Otherwise, a K2 Pro identity or a recognized DSI panel selects Pro. The Plus
tree remains the default. The selector preserves boot arguments, initramfs
addresses and memory reservations. Plus gives watchdog restart first priority.
Pro and K2 give firmware restart first priority.

The manifest lists the embedded boards under `device_trees`. The `models`
list still limits installation and trial packaging to Plus and Pro.

Both F021 configurations in Creality 1.1.8.9 use the same Linux wiring.
`F021_CR0CN200400C10` configures Z alignment on main MCU pin PA15.
`F021_CR0CN200400C10_1` comments out that section and uses different bed
heater settings. Neither configuration establishes whether a physical optical
switch is fitted. These settings belong to Klipper and the main MCU.

For source paths and commands, see [Build the kernel](../development/kernel-build.md).
For acceptance criteria, see [Validate a kernel on hardware](../development/kernel-validation.md).

## Standard kernel and startup contract

The standard shared build enables IPv6, SYN cookies, kexec, and initramfs
support. BPF syscalls and crash-dump support remain disabled. Verify the resolved
`kernel.config` and manifest for the exact image; restricted diagnostic and
`minimal-ssh` profiles have different policies.

The Android image command line appends `init=/sbin/init`. It does not force a
root device or filesystem type for normal installation. The bootloader supplies
the selected root, and Linux detects its filesystem. Compatibility and maintenance
routes have their own root and startup checks. See
[Creality K2 Boot lifecycle and K2 Unlocked boot management](../architecture/boot-lifecycle.md)
for the full handoff, one-time request, and cleanup sequence.

Enabling initramfs support does not mean every image contains an initramfs.
Use the manifest's `boot_config.initramfs_source` to distinguish a direct-root
image from one built with an early userspace. See
[Known boot warnings and rationale](boot-warnings.md) for the retained `rdinit`,
Goodix, GPIO, and firmware lookup messages and their limits.

## USB interrupt coalescing

EHCI executes USB transfers in hardware and notifies Linux when transfers
complete. Interrupt coalescing batches these notifications; it does not set
camera frame rate or USB bus speed. Fewer notifications reduce interrupt
handling overhead, while longer delays can postpone buffer resubmission and
request/response processing.

The supported board trees set the dedicated chamber-camera controller
(`usb@4101000`, marked `k2,chamber-camera`) to 8 ms and the regular USB
controller (`usb@4200000`) to 125 µs. Cartographer and other devices on
regular USB retain their low-latency setting. The 8 ms threshold is
controller-wide: it also delays completion notifications for other devices
if connected to the dedicated camera controller. New board trees must
identify the dedicated camera controller and set the ordinary USB threshold
explicitly, based on their physical wiring. The driver fallback for
controllers without a setting remains 1 ms.

Both models reserve the direct high-speed socket on port 1 of
`usb@4101000` for the chamber camera. The UVC driver checks the active
capture stream before batching. It requires H.264 at 15 FPS (666666 or
666667 units of 100 ns), 1920×1080 on Plus or 1280×720 on Pro and K2. It checks
the controller marker, topology and stream regardless of USB product ID.
A replacement camera on that socket with the same stream also qualifies.
An unrecognized model or a hub connection keeps ordinary handling.

The [UVC patch](../../kernel/patches/6.18.66/0017-uvc-chamber-packet-batching.patch)
allows up to 64 packets per transfer for qualified streams. Only isochronous IN
endpoints with a 125 µs interval qualify. A full transfer covers 8 ms.
Smaller frames or memory pressure can shorten it. The reference camera uses bulk IN. The
[bulk patch](../../kernel/patches/6.18.66/0018-uvc-chamber-bulk-irq.patch)
keeps a completion interrupt on the last of five capture buffers and
schedules an 8 ms EHCI scan for pending partial batches. This is a timer
target, not a guaranteed interrupt rate. Short IN packets can trigger
completion interrupts even without an IOC flag, so transfer batching alone
does not limit the interrupt rate. The scanner uses the existing EHCI
timer and lock. EHCI tracks only bulk IN requests marked by UVC with both
`URB_K2_CHAMBER` and `URB_NO_INTERRUPT` on the dedicated route.
Devices behind a hub and control requests do not receive UVC transfer
batching. All transfers on the dedicated camera controller still share its
8 ms hardware threshold; the external controller stays at 125 µs.

The built-in UVC driver exposes `k2_camera_modes` on capture nodes.
The platform checks the USB host and port before using these modes to map
other camera revisions. The Plus profile requires H.264 at 1080p and the
Pro uses H.264 at 720p, both at 15 FPS. Mapping checks advertised modes. Batching starts only when the driver
opens a matching stream. A fallback device link alone cannot enable it.

The interval is `2^N × 125 µs`. Valid exponents are 0 through 6, up to
8 ms. A valid controller property takes precedence over the global
`ehci_hcd.log2_irq_thresh` parameter. An invalid property leaves the fallback
unchanged. The parameter is read-only after boot and reports the fallback,
not each controller's selected value. Initialization logs report the selected
interval per controller.

| Responsibility | Implementation |
| --- | --- |
| Global fallback | [EHCI default patch](../../kernel/patches/6.18.66/0014-usb-ehci-default-one-ms-interrupt-threshold.patch) |
| Per-controller selection | [Controller threshold patch](../../kernel/patches/6.18.66/0016-usb-ehci-controller-interrupt-threshold.patch) |
| Board settings | [Plus tree](../../kernel/dts/k2-plus.dts), [Pro tree](../../kernel/dts/k2-pro.dts) |
| Isolation and model parity checks | [Controller tests](../../kernel/tests/test_ehci_controller.py) |

The image header needs no EHCI argument. When rebasing Linux, verify property
precedence, range validation and controller-register programming. Use the
[USB performance procedure](../development/kernel-validation.md#camera-streaming-performance)
to check CPU cost, frame delivery and latency. Matching controller definitions
does not replace physical validation of a model's connector wiring.

Normal builds include IRQ-time accounting so CPU statistics distinguish interrupt
handling from other kernel work. Tracing and USB monitoring remain disabled.

## K2 Plus SPI panel startup

The four ST7701 SPI panel profiles use the same open-flow delays in Creality
1.1.8.0: panel reset and preparation, initialization commands, a 200 ms wait,
TCON scanout enable, a 150 ms wait, then backlight enable. The LC profile is
present in the stock bootloader; the other three also have kernel callbacks.
The shared stock kernel executes each callback before its associated delay
(the `disp_lcd_enable` loop at `0xc03d6a30`–`0xc03d6a54` in the reference
kernel). The verified reference is the decompressed ARM kernel payload from [Creality
1.1.8.0](https://file2-cdn.creality.com/file/f6cd77396fd708ed5f68bac33567fa35/CR0CN240110C10_R_202611020923_ota_img_V1.1.8.01.img),
SHA-256 `94b58226665d98a61070f3fe14855b91e52b8b7a92becff743423cf28ac49ecd`.

The [SPI open-flow patch](../../kernel/patches/6.18.66/0021-drm-sun4i-k2-spi-open-flow.patch)
prepares only these four panels before enabling the sun4i CRTC's TCON. The
panel driver waits after commands and before DRM enables the backlight. A
failed preparation is not repeated by the encoder and cannot enable its
backlight; the CRTC still maintains its normal vblank lifecycle. The existing
panel reset, command tables, SPI bit framing, mode timings, and shutdown
sequence remain unchanged. The TJC, LC6 and DC profiles configure serial
GPIO directions after reset, as stock does; LC retains its existing GPIO
and reset sequence. GC9503, DSI and other native DRM paths retain their
existing enable order.

The [SPI lifecycle tests](../../kernel/tests/test_spi_open_flow.py) exercise
these callbacks with modeled GPIO and DRM panel-state transitions. A
successful framebuffer or emulated boot does not establish optical display
behavior. Validate the affected panels on physical printers, including
repeated starts from stock firmware.

## DSI panel reset and pin configuration

K2 Pro and base K2 share a two-lane DSI connection. The board tree assigns
PD0–PD5 to the DSI function, with 30 mA drive strength and bias disabled.
Both DSI panel types use PE13 and PD19 for reset. The driver selects the
panel-specific sequence from the bootloader's `lcm_id` argument, not from
the presence of the secondary reset GPIO.

The ST7701 TJC and NV3049 sequences are:

| Panel | PE13 (primary) | PD19 (secondary) |
| --- | --- | --- |
| ST7701 TJC | High 50 ms, low 50 ms, high 20 ms | High 30 ms, low 30 ms, high 150 ms |
| NV3049 | Low, then high | High 10 ms, low 10 ms, high 70 ms |

The TJC reset sequence and DSI pin configuration match the shared board in
[Creality firmware 1.1.8.3](https://file2-cdn.creality.com/file/40221eb2684f795cac326080ea3c0135/CR0CN200400C10_R_202610280949_ota_img_V1.1.8.3.img)
and 1.1.8.9. The Plus RGB panel does not use PD19 as a secondary reset.

The ST7701 TJC uses the stock non-burst video mode: two DSI lanes, RGB888
pixel stream at 25 MHz, and RGB666 dithering for the panel. The stock
`lcd_dsi_if=0`, `lcd_dsi_format=0`, and `lcd_frm=1` values follow the
[Allwinner LCD parameter definitions](https://docs.allwinnertech.com/docs/soc/f102-melis/en/software/display/lcd/).
For this 480×800 mode with 510 horizontal pixels total, burst mode would
underflow the DSI host's instruction-loop delay calculation (22 − 50).
The TJC command table follows the executed stock payloads and delays,
including DCS pixel format `3A 66` and display-on `29 00` followed by
254 ms. Unlike the shorter unexecuted delay-table parameter bytes, the
stock callback reads the count field, which is 254 ms for those entries.
The panel waits another 60 ms before the host starts high-speed video,
allowing the final low-power write to finish. The native DSI backend retains
its normal backlight sequencing; NV3049 and Plus RGB profiles are unchanged.

These settings match the stock video profile and panel command
sequence. Framebuffer readback and emulated initialization alone cannot
establish visible panel output.

## Display mixer routing

On K2 Pro and K2 the DSI module clock comes from TCON TOP. Its driver registers
the gate when DRM binds the display components. If DSI requests the clock
during probe, it cannot join that group and the framebuffer never appears.
The [D1 DSI patch](../../kernel/patches/6.18.66/0020-drm-d1-dsi-clock-at-bind.patch)
requests the module clock at bind time, before creating the encoder. The
bus clock stays in probe. The Pro device tree still uses the hardware gate.
K2 Plus uses the RGB path.

The D1/T113 TCON TOP block selects which display output receives each mixer.
K2 uses DE0 for LCD0. During initialization, the kernel routes the unused DE1
mixer to output 2, leaving DE0 on LCD0. This sets `TCON_TOP_PORT_SEL_REG` to
`0x20` instead of routing both mixers to output 0.

Routing both mixers to the same output can produce intermittent color tinting
on T113, as described in the [upstream TCON routing discussion](https://lists.openwall.net/linux-kernel/2024/06/28/1237).
The correction belongs in TCON TOP initialization, before the display starts.
It does not change framebuffer colors, panel commands, or gamma tables.

The [routing patch](../../kernel/patches/6.18.66/0015-drm-d1-separate-initial-mixer-routes.patch)
selects this initial value for `allwinner,sun20i-d1-tcon-top`, used by both K2
board trees. R40 and H6 retain their existing defaults. Both K2 models retain
the DE0-to-LCD0 route and their own panel configuration. Physical qualification
on one model does not establish color correctness on the other.

When updating Linux, check initialization and later writes to
`TCON_TOP_PORT_SEL_REG` in `drivers/gpu/drm/sun4i/sun8i_tcon_top.c`.
Preserve distinct mixer routes through display enable and disable operations.
The [routing regression test](../../kernel/tests/test_tcon_routes.py) checks the
compiled initialization helper, unchanged defaults for other compatibles,
repeatable patch application, and refusal of unexpected source context.
Use the [display validation procedure](../development/kernel-validation.md#display-colors)
to verify physical output across boots.

## Firmware-owned memory

The K2 board definitions reserve `0x41900000` through `0x41ffffff` for the
stock secure firmware and its shared memory. PSCI CPU power-management calls
enter this firmware after Linux has started. Keep this region unavailable to
Linux's page allocator and kexec when changing the kernel or device trees.
A larger Linux-visible RAM total is not an improvement if firmware-owned
memory has become allocatable.

Two reservation mechanisms must be preserved:

- The fixed `/memreserve/` entry in each compiled board tree protects the
  secure-firmware region, including boots without an incoming FDT.
- The incoming FDT reservation table carries bootloader-selected allocations,
  including display buffers. The ARM selector merges those entries into the
  selected board tree and skips exact duplicates on repeated handoffs.

Named `/reserved-memory` nodes are separate from the FDT reservation table.
Inspect both when comparing kernels or troubleshooting memory corruption.
Additional bootloader reservations must survive even when the compiled tree
already reserves the secure-firmware region.

### Implementation and Linux upgrades

| Responsibility | Source |
| --- | --- |
| Fixed secure-firmware reservation | `/memreserve/` in [K2 Plus DTS](../../kernel/dts/k2-plus.dts) and [K2 Pro DTS](../../kernel/dts/k2-pro.dts) |
| Incoming reservation merge and duplicate handling | `k2_copy_reservations()` and `k2_has_reservation()` in the [ARM selector](../../kernel/boot/k2-device-tree.h) |
| Decompressor hook and workspace | [ARM selector patch](../../kernel/patches/6.18.66/0010-arm-select-embedded-k2-device-tree.patch), applied by the [support script](../../kernel/build/apply-kernel-support.py) |
| Build and handoff verification | [Shared-image audit](../../kernel/tests/audit-shared-boot.py) |

When rebasing onto a newer Linux version, retain the selector hook in the ARM
decompressor and confirm that its libfdt build provides the reservation-reading
and insertion APIs. Preserve the fixed reservation in both embedded trees and
leave enough workspace to merge incoming entries before packing the selected
tree. Check that kernel, tree, initramfs, and decompressor workspace placement
also respect the firmware-memory layout. The [Linux upgrade checklist](../development/kernel-build.md#change-the-upstream-linux-version)
covers the other build inputs and qualification steps.

### Troubleshoot missing or conflicting reservations

1. Match the running image to its manifest and matching modules. A release
   string alone does not identify the compiled device trees.
2. Run the [shared-image audit](../development/kernel-build.md#verify-the-build)
   against that image and its compressed ELF. A failure here points to the
   build inputs or selector; resolve it before another hardware trial.
3. Read the live FDT reservation table on the printer. These commands inspect
   state without changing boot settings or hardware:

   ```sh
   python3 - <<'PYCODE'
   import struct
   from pathlib import Path

   tree = Path('/sys/firmware/fdt').read_bytes()
   offset = struct.unpack_from('>I', tree, 16)[0]
   while offset + 16 <= len(tree):
       address, size = struct.unpack_from('>QQ', tree, offset)
       offset += 16
       if size == 0:
           break
       print('0x%08x..0x%08x (%d bytes)' % (address, address + size - 1, size))
   PYCODE
   dmesg | grep -iE 'reserved|psci|optee|memory:'
   ```

4. Check that the entries collectively cover the secure-firmware region and
   retain the bootloader's other allocations. Overlapping entries may describe
   the same protected memory. Compare coverage, not just entry counts or names;
   `/proc/iomem` may not label every FDT reservation separately.

| Symptom | Next check |
| --- | --- |
| Compiled trees are correct but the live table differs | Verify the image hash, selected model, incoming FDT, and decompressor hook. |
| Reservations accumulate across handoffs | Inspect exact-pair duplicate handling in `k2_copy_reservations()`. |
| PSCI works during startup but later calls hang | Verify firmware-memory protection first. An early version query does not establish runtime CPU-off support. |
| Cold boot works but kexec stalls | Check the source kernel's reservations, CPU shutdown, candidate tree, and matching modules. Lost SSH alone does not locate the failure. |

If the running kernel lacks firmware reservations, boot a corrected image
through the normal bootloader before testing kexec. Restarting services cannot
restore firmware memory that Linux may already have reused. Use the
[hardware validation procedure](../development/kernel-validation.md) for CPU
hotplug or handoff tests; the read-only checks above do not establish a safe
handoff by themselves.

## Kexec support

The standard kernel enables `CONFIG_KEXEC` and ARM CPU hotplug so a running
K2 Unlocked system can load a replacement kernel into RAM. The builder and
shared-image audit require these settings in the resolved configuration.
Crash-dump support is disabled; this does not configure kdump or reserve crash
kernel memory.

A handoff also requires a loadable kernel payload, the correct device tree and
boot arguments. The Alpine base image includes pinned ARMv7 `kexec-tools` and
its library dependencies; it does not run kexec automatically. The Android
`.img` is the firmware boot container; do not pass it directly to kexec as a raw
Linux kernel.
Enabling kexec in the candidate does not enable it in a running stock kernel.

Kexec bypasses U-Boot and does not itself change the persistent boot slot.
Device shutdown and reinitialization still need a separate hardware test,
including both CPUs, storage, networking and peripherals. A compatibility-check
pass or successful build does not establish that the handoff works. A failed
handoff may require a power cycle to return through the normal bootloader.

## Optional compressed swap

The standard kernel ships zram, its zsmalloc allocator, and the LZ4 compressor
as modules. LZ4 is the selected zram default compressor. Swap support remains
built in, but the firmware does not load zram or create or enable swap at boot.
There is no automatic eMMC swap file or zram writeback device.

Unused modules occupy storage without allocating a zram pool or doing
compression work. Existing built-in LZ4 decompression remains available for
SquashFS. Enabling swap later requires an explicit userspace configuration;
measure memory pressure and print timing before selecting a size or policy.

The resolved build configuration and `modules.tar` contain the module support.
The kernel builder rejects standard builds that accidentally make these
backends built-in or omit them. Restricted diagnostic profiles are unchanged.

## Hardware camera-frame conversion

The `k2-g2d` module exposes the T113 G2D mixer as a V4L2 memory-to-memory
converter on both Plus and Pro. It accepts decoded NV12 frames and produces packed RGB24 buffers. RGB24
input is also available for copy/scaler validation. The scaler also handles chroma
reconstruction and optional resizing. Rotation and flip controls are omitted.
No graphics server, compositor or userspace graphics library is required.

Discover the device by its `k2-g2d` name in
`/sys/class/video4linux/video*/name`; video node numbers depend on probe order.
Use the standard V4L2 output/capture queues with MMAP or DMA-BUF buffers.
Set input colorimetry and quantization explicitly: BT.601 and BT.709, with
limited or full range, select different conversion coefficients. Set
`V4L2_PIX_FMT_PRIV_MAGIC` when supplying extended single-planar color fields.
Full-range input uses zero-based blender arithmetic so dark luma is not
raised to the limited-range black value of 16. Respect the
negotiated `bytesperline` and `sizeimage`; RGB24 output may contain row padding.
The hardware limit is 2048 pixels per dimension. Loading the driver does not
convert camera streams automatically; a consumer must submit decoded frames.

Both device trees describe the dedicated block at `0x05410000`, its IRQ 89,
G2D module/bus/MBUS clocks and exclusive G2D reset. The driver does not access
framebuffer or display-controller registers. The engine clocks are disabled
when no conversion client is open. The fixed SoC device does not expose sysfs
unbind controls, so open video handles cannot outlive a manual driver detach.
Completion runs in a threaded IRQ and retires the previous frame timeout before
starting another job. Buffer allocations use existing DMA/CMA
facilities; the driver adds no fixed memory reservation.

The V4L2 frontend and mixer tables were adapted from
[YuzukiHD's GPL-2.0-or-later G2D driver](https://github.com/YuzukiHD/linux-mainline/tree/19af183557d96c176fa37cbb3788a089c1129dfd/drivers/media/platform/sunxi/sun252i-g2d).
The T113 backend uses its own register-command-queue controls and completion
interrupt. The newer F101 control-register layout must not be used on T113. The T113
register and resource reference is the
[Allwinner vendor implementation](https://github.com/MYIR-ALLWINNER/myir-t1-kernel/tree/develop-yt113-L5.4.61/drivers/char/sunxi_g2d).

For troubleshooting, check module loading, the platform device's driver link,
DMA allocation errors and conversion timeout messages. A video node proves
registration, not correct conversion. Validate primary colors, grayscale,
RGB byte order, both color ranges, padded strides, repeated conversions and
concurrent decoding before relying on the path. Compare CPU cost and buffer
copying with software conversion using the same frame dimensions.
