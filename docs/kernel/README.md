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
the K2 version suffix taken from `kernel/VERSION`. For example, Linux
`6.18.66` and K2 kernel version `0.1.0` produce
`6.18.66-k2unlocked-0.1.0.img`.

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
