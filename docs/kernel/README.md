# K2 kernel

Use this reference to identify the kernel build artifacts and understand how the kernel boots
on K2 Plus and K2 Pro. Base K2 is outside the shared build target.

## Kernel build artifacts

With the output directory used in the [build guide](../development/kernel-build.md),
the shared builder writes these files to `kernel/artifacts/<kernel-release>/`.

| File | Contents and use |
| --- | --- |
| `KERNEL_RELEASE.img` | The shared Android v2 boot image. It contains the compressed ARM kernel and the embedded K2 Plus and K2 Pro device trees, within the 16 MiB boot slot. Use this image for firmware assembly and the K2 kernel compatibility check. |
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

During ARM decompression, the kernel selects the Pro device tree when the
incoming tree identifies K2 Pro or the boot arguments contain the matching
Pro panel identifier. The Plus tree is the default. The selector preserves
the bootloader's boot arguments, initial-RAM-filesystem addresses, and memory
reservation table. The K2 kernel compatibility check verifies stock model and
boot inputs before staging.

The active device tree also selects the restart policy. K2 Plus gives its
watchdog first priority. K2 Pro gives firmware restart first priority.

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

The driver fallback is `log2_irq_thresh=3`, giving 1 ms. Both K2 Plus and
K2 Pro device trees set `k2,log2-irq-threshold = <6>` on `usb@4101000`,
selecting 8 ms for the camera controller. The external USB controller at
`usb@4200000` has no override and retains the 1 ms fallback. Controller
addresses describe the SoC hardware; USB bus numbers assigned at boot are
not configuration identifiers.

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

## Display mixer routing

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
