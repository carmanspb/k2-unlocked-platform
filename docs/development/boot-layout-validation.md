# Validate the boot-image layout

Use this procedure to verify the image envelope and the compiled board
selector on a Linux host. See the
[boot-image memory layout](../architecture/boot-layout.md) for load addresses.

1. Confirm that the image fits the 16 MiB kernel slot. Use the image and
   compressed ELF produced by the same [kernel build](kernel-build.md).
2. Run the [compiled selector audit](kernel-build.md#verify-the-build).
   Confirm the expected board tree for each modeled input and verify that
   the original boot arguments survive selection.
3. Compare the SHA-256 digest of the boot image with the firmware assembly
   input. Check that its module release matches the module archive.

Record image hashes and host results in the PR or release record. Use
[hardware validation](kernel-validation.md) for printer-side acceptance.
