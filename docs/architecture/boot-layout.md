# Boot-image memory layout

The Android header, compressed kernel, appended tree and bootloader-selected tree must agree on the memory handoff. QEMU's default load address does not establish this contract for a printer image.

| Region | Address or constraint |
| --- | --- |
| Kernel entry | `0x40008000` |
| Separate bootloader FDT | `0x42800000` |
| Boot-image input | `0x43000000` |
| FDT and decompression workspace | Must not overlap for the actual payload sizes |
| DSP and shared buffers | Preserve the device tree's coprocessor reservations |

Both packaged trees must retain the profile's hardware restrictions. An unrestricted tree cannot substitute for either copy. Recalculate bounds after changes to compression, configuration or initramfs size. The bootloader must select the intended control tree; putting a tree in the image does not select it.

Preserve the original/default slot and use the qualified one-time path. Memory-layout checks do not establish electrical compatibility, secure-monitor behavior, reset or recovery.

See [boot-layout validation](../development/boot-layout-validation.md) for the SVC/HYP emulator commands and acceptance checks, and [hardware validation](../development/kernel-validation.md) for live-trial requirements.
