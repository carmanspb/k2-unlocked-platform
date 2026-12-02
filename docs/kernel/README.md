# K2 kernel

Use this reference to identify the kernel artifact and understand how it boots
on K2 Plus and K2 Pro. Base K2 is outside the shared build target.

## Image and modules

The shared build produces one Android v2 boot image with a 16 MiB slot
envelope. The image contains the compressed ARM kernel and the embedded device
trees. The release name is `LINUX_VERSION-k2unlocked-KERNEL_VERSION`, where
`KERNEL_VERSION` comes from `kernel/VERSION`. The image adds the `.img`
extension. Loadable modules belong under `/lib/modules/KERNEL_RELEASE/`.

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
