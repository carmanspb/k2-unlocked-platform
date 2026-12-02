# Firmware assembly contract

Use this reference to select Platform artifacts and determine when they can
be reused. Platform builds the kernel and base filesystem. The main K2
Unlocked repository assembles and releases the installable firmware.

| Input | Producer | Assembly use |
| --- | --- | --- |
| Shared boot image and matching module archive | Platform kernel build | Supplies the kernel, embedded board device trees, and loadable drivers installed under `/lib/modules/KERNEL_RELEASE/`. |
| Alpine base archive and build manifest | Platform base build | Supplies ARMv7 musl userland, locked dependencies, prebuilt Python environments, accounts, and base services. |
| Applications and model defaults | Component and configuration repositories | Supplies application binaries and assets, printer presets, and application configuration. |
| Installable package and signed metadata | K2 Unlocked firmware assembly | Selects application services and configuration, combines the inputs, and records the boot and root filesystem payload identities. |

## Reuse and verification

- Match the boot image and modules to the same build manifest. Use the
  recorded artifact digests as well as the kernel release. The K2 kernel
  compatibility check uses the same kernel that the firmware installs.
- Rebuild the kernel when its source, configuration, device trees, drivers,
  or embedded initramfs inputs change. Rebuild the Alpine base when its
  dependency locks, runtime layout, or Platform services change. An
  application-only change can reuse the artifacts when their interfaces and
  dependencies still match.
- Kernel board coverage and installer support are independent. The shared
  kernel includes K2 Plus and K2 Pro device trees. The current factory
  identity and storage qualification for this installation flow cover K2 Plus.
- Assign the firmware version at assembly. The kernel release and Alpine
  Platform version come from their own version files and can stay the same
  across firmware releases.

See [build identity](build-versioning.md) for version sources, the
[development guides](../development/README.md) for build commands, and the
[K2 Unlocked OTA package preparation guide](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/ota-package-preparation.md)
for package assembly and release requirements.

## Installer handoff

For signed firmware, prepare a candidate root filesystem in the
distribution. The Platform
[maintenance runtime preparer](../../platform/update/prepare-maintenance-runtime.py)
takes that filesystem as input. The
[initramfs packer](../../platform/update/pack-maintenance-initramfs.py)
combines the runtime with the distribution's verifier, trusted public
key, and reviewed boot argument template. Build the final shared kernel
with that archive passed to `--maintenance-initramfs`. Pin the final boot
image in the distribution manifest and stage the final assembly with that
manifest. The finalizer checks that the boot bytes match the pinned input.

The distribution's `packaging/prepare_ota.py` validates inputs and can
stage the filesystem with `--assemble`. Signed payload finalization is
a separate step in `packaging/finalize_update.py` in checkouts that
contain the finalizer. For a shared kernel, use an assembly revision whose
finalizer accepts a shared-kernel manifest. The older K2 Plus-only finalizer
expects a model-specific manifest. Finalization consumes the staged workspace, final boot
image, matching modules and maintenance artifacts. The finalizer
checks the kernel build manifest against the embedded maintenance inputs.
Keep signing keys with the distribution release process.

See the [developer quickstart](../development/getting-started.md) for the
host-only build and artifact checks.
