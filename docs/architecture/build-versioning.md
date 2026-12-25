# Build identity

Use this reference to match the boot image, module archive, and base filesystem
during firmware assembly.

| Identity | Source and use |
| --- | --- |
| Linux release | Upstream version and source digest pinned by the kernel builder. |
| K2 kernel release | Semantic kernel version provides the K2 suffix after the Linux release. |
| Platform version | CI advances this version for Alpine base or production kernel changes. See [Platform versioning](../development/platform-versioning.md#platform-and-kernel-versions) for release inputs. |
| Compatibility Check | Internal semantic version that tracks its own inputs and kernel changes; included in every Platform release. |
| Firmware version | The main K2 Unlocked project assigns the distribution release version. |

The kernel builder verifies the resolved Linux release and records artifact
digests. Modules install under `/lib/modules/KERNEL_RELEASE/`. Versioned Alpine
builds record the Platform version and source revision in
`/etc/k2-unlocked/build.json`. Match artifact hashes during assembly.
See [Choose versions and prepare a release](../development/platform-versioning.md).
