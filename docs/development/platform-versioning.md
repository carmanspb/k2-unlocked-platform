# Choose versions and prepare a release

Maintainers choose the version for each artifact and verify the build inputs
before release. The [build identity reference](../architecture/build-versioning.md)
describes how those versions appear on the printer.

## Version files

Use `kernel/VERSION` for the K2 suffix in
`LINUX_VERSION-k2unlocked-KERNEL_VERSION`. Use `platform/VERSION` for the
Alpine userspace release. Firmware release versions belong to the main
K2 Unlocked project.

The module archive belongs to the exact kernel release used by firmware assembly.

## Prepare the artifacts

1. Select the source revisions and pinned toolchain.
2. Build the [shared kernel](kernel-build.md) and the [Platform archive](alpine-base.md).
   The Alpine builder accepts `--build-mode candidate` for a versioned local
   build. Both candidate and release modes require a clean checkout.
   Release mode also checks that the corresponding tag points at HEAD.
3. Compare the kernel SHA-256 with the firmware assembly input.
4. Build and verify the [compatibility bundle](compatibility-build.md) when
   releasing the K2 kernel compatibility check.
5. Prepare the release with the boot image, matching modules and kernel
   manifest, and the Platform archive and manifest. Include checksums and the
   qualification scope for those files.

Record run outcomes in the release or PR. Keep machine-specific setup,
credentials, private evidence, and recovery backups outside release assets.
