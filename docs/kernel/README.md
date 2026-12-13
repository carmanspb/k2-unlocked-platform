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
the bootloader's boot arguments and initial-RAM-filesystem addresses. The
K2 kernel compatibility check verifies stock model and boot inputs before staging.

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

The driver default is `log2_irq_thresh=3`. The interval is
`2^log2_irq_thresh × 125 µs`, giving 1 ms. This default applies to every EHCI
controller initialized by the driver. Devices handled by other host-controller
drivers are outside this setting's scope.

| Responsibility | Implementation |
| --- | --- |
| Default and explicit parameter override | `log2_irq_thresh` in Linux `drivers/usb/host/ehci-hcd.c` |
| Source customization | [EHCI default patch](../../kernel/patches/6.18.66/0014-usb-ehci-default-one-ms-interrupt-threshold.patch) |
| Patch application | `apply_ehci_threshold_patch()` in [kernel support](../../kernel/build/apply-kernel-support.py) |
| Repeatable application and override regression | [Kernel tests](../../kernel/tests/test_kernel.py) |

The default is compiled into the kernel. The shared image header does not
supply an EHCI argument, and raw-kernel handoffs need no additional argument.
An explicit `ehci_hcd.log2_irq_thresh=N` argument overrides the default at
startup. Linux accepts values from 0 through 6; these represent 125 µs through
8 ms. The sysfs parameter is read-only:

```sh
cat /sys/module/ehci_hcd/parameters/log2_irq_thresh
```

When updating Linux, check the parameter's initialization, range validation,
and controller-register programming before rebasing the patch. Preserve the
explicit override and verify that the image builder does not add a second
configuration source. Use the [USB performance procedure](../development/kernel-validation.md#camera-streaming-performance)
to evaluate CPU cost, transfer completion, and latency for attached devices.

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
