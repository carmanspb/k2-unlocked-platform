# Firmware assembly contract

Use this reference to select Platform artifacts and determine when they can
be reused. Platform builds the kernel and base filesystem. The main K2
Unlocked repository assembles and releases the installable firmware.

| Input | Producer | Assembly use |
| --- | --- | --- |
| Shared boot image and matching module archive | Platform kernel build | Supplies the kernel, embedded board device trees, and loadable drivers installed under `/lib/modules/KERNEL_RELEASE/`. |
| Platform rootfs archive and manifest from `platform/artifacts/<platform-version>/platform/` | Platform build | Supplies ARMv7 musl userland, locked dependencies, prebuilt Python environments, accounts, and base services. |
| Applications and model defaults | Component and configuration repositories | Supplies application binaries and assets, printer presets, and application configuration. |
| Installable package and signed metadata | K2 Unlocked firmware assembly | Selects application services and configuration, combines the inputs, and records the boot and root filesystem payload identities. |

## Reuse and verification

- Match the boot image and modules to the same build manifest. Use the
  recorded artifact digests as well as the kernel release. The K2 kernel
  compatibility check uses the same kernel that the firmware installs.
- Rebuild the kernel when its source, configuration, device trees, drivers,
  or embedded initramfs inputs change. Rebuild from the first affected
  [filesystem layer](../development/alpine-base.md#rebuild-after-a-change). An
  application-only change can reuse the artifacts when their interfaces and
  dependencies still match.
- Assign the firmware version at assembly. The kernel release and Alpine
  Platform version come from their own version files and can stay the same
  across firmware releases.

See [build identity](build-versioning.md) for version sources, the
[development guides](../development/README.md) for build commands, and the
[K2 Unlocked OTA package preparation guide](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/ota-package-preparation.md)
for package assembly and release requirements.

## SquashFS root slot

The firmware assembler adds the selected applications, service definitions,
defaults, and matching kernel modules to the Platform root filesystem, then
exports the complete tree as a tar archive with its numeric owners and
permissions. The [slot packer](../../platform/build/build-slot-rootfs.py)
converts that archive into the root filesystem payload for the firmware
package. See the [build command and prerequisites](../development/alpine-base.md#squashfs-slot-packer).

The payload is a 300 MiB ext4 slot image. It contains a read-only,
Zstd-compressed SquashFS base and a dynamically sized ext4 writable image.
The packer measures the outer ext4 free space and reserves room for metadata
and full allocation of the writable image.
At boot, the slot's `/sbin/init` mounts both images, starts Alpine from
their merged OverlayFS root, and leaves the ext4 container mounted at
`/.k2-slot`. The shared kernel must provide built-in loop, Zstd SquashFS,
OverlayFS, and devtmpfs support.

APK installs and other root filesystem writes persist in the slot's writable
layer across reboots. Replacing the entire slot image also replaces that
layer. Printer settings, calibration, and application state persist on UDISK
under the [Platform storage layout](platform-storage.md).

After booting the assembled firmware, measure the compressed image and
writable capacity on the running system:

```sh
stat -c '%n %s bytes' /.k2-slot/base.squashfs /.k2-slot/writable.ext4
findmnt -n -o FSTYPE /
df -k /
```

The writable image size is the ext4 container's logical size. Use the available space
reported for the merged root to assess how much room APK installs have.
Verify the exact assembled payload through the firmware install and reboot
flow before release. A Developer Boot run exercises the slot layout and
writable layer through the one-time boot path.

## Installer handoff

For signed firmware, prepare a candidate root filesystem in the
distribution. The Platform
[maintenance runtime preparer](../../platform/update/prepare-maintenance-runtime.py)
takes that filesystem as input. The
[initramfs packer](../../platform/update/pack-maintenance-initramfs.py)
combines the runtime with the distribution's verifier, trusted public
key, and reviewed boot argument template. Build the final shared kernel
with that archive passed to `--maintenance-initramfs` before packaging the
[K2 kernel compatibility bundle](../development/compatibility-build.md).
Check the shared kernel manifest's `boot_config` for the resolved
compression and initramfs source. Use the same final boot image SHA-256
in the compatibility bundle and the distribution manifest. Stage the
final assembly with that manifest.

Before finalizing, verify the SHA-256 of `modules.tar` against the kernel
manifest and confirm its module release matches the boot image's kernel
release. The finalizer checks that the boot bytes match the pinned input.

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
