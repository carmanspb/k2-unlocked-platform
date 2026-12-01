# Boot-image memory layout

A K2 boot image passes a compressed ARM kernel and a device tree through the stock
bootloader. This reference explains the memory addresses used by that handoff and the
reservations that image preparation preserves.

The Android header, appended tree and bootloader-selected tree describe one consistent
layout. A kernel that boots at QEMU's default address has not yet been checked at these
printer addresses.

| Region | Address or constraint |
| --- | --- |
| Kernel entry | `0x40008000` |
| Separate bootloader FDT | `0x42800000` |
| Boot-image input | `0x43000000` |
| FDT and decompression workspace | Must not overlap for the actual payload sizes |
| DSP and shared buffers | Preserve the device tree's coprocessor reservations |

Both tree copies carry the selected profile's hardware restrictions. Substituting an
unrestricted tree changes what the kernel can initialize. Compression, configuration and
initramfs-size changes can also change decompression bounds, so each resulting payload
needs a new layout check. The bootloader's selected control tree determines which
description Linux receives; merely including a DTB in an image does not select it.

Preserve the original/default slot and use the qualified one-time path. Memory-layout
checks do not establish electrical compatibility, secure-monitor behavior, reset or
recovery.

See [boot-layout validation](../development/boot-layout-validation.md) for the SVC/HYP
emulator commands and acceptance checks, and [hardware
validation](../development/kernel-validation.md) for live-trial requirements.
