# Build identity

Use this reference to match the boot image, module archive, and base filesystem
during firmware assembly.

| Identity | Source and use |
| --- | --- |
| Linux release | Upstream version and source digest pinned by the kernel builder. |
| K2 kernel release | `kernel/VERSION` provides the K2 suffix after the Linux release. |
| Platform version | `platform/VERSION` provides the default base filesystem version. The draft workflow uses the entered version for the build and its release tag. |
| Firmware version | The main K2 Unlocked project assigns the distribution release version. |

The kernel builder verifies the resolved Linux release and records artifact
digests. Modules install under `/lib/modules/KERNEL_RELEASE/`. Versioned Alpine
builds record the Platform version and source revision in
`/etc/k2-unlocked/build.json`. Match artifact hashes during assembly.
See [Choose versions and prepare a release](../development/platform-versioning.md).
