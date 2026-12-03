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

## GitHub Actions builds

Pull requests run the host suite. A push to `develop` reruns that suite on
the resulting commit and attaches the shared kernel and all four Platform
outputs to its Actions run. The build index records the source commit,
a `git describe` label, and the original source and checksums of each
artifact. To print the same label locally, run
`python3 .github/scripts/build-artifacts.py identity`. Source exports use
the version file and the label `exported`.

For a release, run **Main release build** on a `main` revision that contains
the workflow and build sources. Enter the version in `platform/VERSION`.
The run can reuse matching outputs from the latest successful `develop`
build. Each layer's key includes its source inputs and the digests of the
parent outputs it consumes. Missing cached inputs are rebuilt.

Select **Publish** in the manual run to create the tagged release with the
kernel, modules, Platform archive, developer boot ZIP, and build index.
The Actions run also retains the Alpine and Linux base intermediate
archives for 14 days. A version with a prerelease suffix is published as
a prerelease.

Artifact builds use Ubuntu 26.04 x64 for the cross-build tools and ext4
archive support and run the host tests on the same runner. PR verification
uses Ubuntu 24.04 x64. Cold
builds install the missing host tools. Cached artifact layers skip their
builders and package installation.
