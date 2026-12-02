# Build version identity

The kernel, Alpine userspace and firmware assembly have independent versions.
See the [release guide](../development/platform-versioning.md) for artifact names
and local release preparation.

| Version | Source | Used by |
| --- | --- | --- |
| Upstream Linux | Source version and SHA-256 pinned by the kernel builder | Download, source validation and kernel release prefix |
| K2 Unlocked kernel | `kernel/VERSION` | Shared boot image, `uname -r` and the module directory |
| Platform userspace | `platform/VERSION` | Base userspace metadata and the Platform release tag |
| Firmware | Main K2 Unlocked assembly and release manifest | Distribution and update selection |

The shared kernel builder sets `CONFIG_LOCALVERSION` and disables automatic
suffixes. It checks the kernel build's resolved release against
`<linux-version>-k2unlocked-<kernel-version>`. Modules use
`/lib/modules/<exact-kernel-release>/`. Keep their archive with the matching
image and manifest.

The K2 Plus and K2 Pro trees are embedded in that one image. The manifest
records the supported models, resolved release, compiler, source inputs, and
artifact hashes. Compatibility packaging and firmware assembly both use the
versioned image unchanged. The compatibility packaging adds the trial
userspace separately. Firmware packaging verifies the image against its
selected assembly input.

A versioned Alpine build records the Platform version and clean source
revision. Release mode also requires a matching `v<platform-version>` tag.
The installed `/etc/os-release` exposes `K2_PLATFORM_VERSION` and `BUILD_ID`.
The complete base build record is at `/etc/k2-unlocked/build.json`.

Hashes identify exact artifacts. Physical qualification records apply to the
tested bytes, model and boot route.
