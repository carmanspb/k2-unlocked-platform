# Boot-image memory layout

Use this reference to check the addresses in a K2 Android boot image. The
bootloader hands the compressed ARM kernel and device-tree data to Linux.

| Region | Address or constraint |
| --- | --- |
| Kernel entry | `0x40008000` |
| Separate device tree loaded by the bootloader | `0x42800000` |
| Boot image input | `0x43000000` |
| Boot slot | 16 MiB |

Check compressed payload size and device-tree placement together. Kernel
decompression and device-tree work areas must stay within their intended
ranges. Preserve device-tree reservations for shared memory and
coprocessors.

See [Validate boot-image layout](../development/boot-layout-validation.md)
for the host checks.
