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

## Firmware-owned memory

The board trees reserve `0x41900000` through `0x41ffffff` for the stock secure
firmware and its shared memory. This memory remains in use after U-Boot hands
control to Linux. PSCI CPU power-management calls enter that firmware.
Linux and the kexec allocator must not reuse it as ordinary RAM.

The ARM selector also copies the incoming FDT reservation table into the
selected board tree, preserving bootloader-selected allocations such as display
memory. Exact duplicate entries are skipped so repeated handoffs do not grow
the table. The fixed secure-memory reservation remains present when no incoming
FDT is available. Named `/reserved-memory` nodes and the FDT reservation table
are separate mechanisms; checking only the named nodes misses these entries.

The [shared-image audit](../development/kernel-build.md#verify-the-build)
checks the fixed reservation in both board trees and emulates preservation of
incoming reservations across model selection and repeated handoffs. On hardware,
inspect the live `/sys/firmware/fdt` reservation table and Linux's reserved-memory
accounting before qualifying a new boot path.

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
