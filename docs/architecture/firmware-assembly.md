# Firmware assembly contract

Use this reference to select Platform artifacts and determine when they can
be reused. Platform builds the kernel and base filesystem. The main K2
Unlocked repository assembles and releases the installable firmware.

| Input | Producer | Assembly use |
| --- | --- | --- |
| Shared boot image and matching module archive | Platform kernel build | Supplies the kernel, embedded board device trees, and loadable drivers installed under `/lib/modules/KERNEL_RELEASE/`. |
| Platform rootfs archive and manifest from `platform/artifacts/<platform-version>/platform/` | Platform build | Supplies ARMv7 musl userland, locked dependencies, prebuilt Python environments, accounts, and base services. |
| ARMv7 Platform Services package | Platform Services | Supplies executable startup services and their OpenRC definitions. Assembly selects the splash, boot cleanup, and runtime services. |
| Applications and model defaults | Component and configuration repositories | Supplies application binaries and assets, printer presets, and application configuration. |
| Firmware ZIP and release metadata | K2 Unlocked firmware assembly | Selects application services and configuration, combines the inputs, and records the boot and root filesystem payload identities. |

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
  Platform version have independent release identities and can stay the same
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
The packer measures space after compression on every build, allows 64 KiB
for extent metadata and rounds the remaining capacity down to whole MiB
after reserving 8 MiB. It allocates every writable block inside the outer
filesystem and checks extent coverage, free space and byte-for-byte readback.
At boot, the slot's `/sbin/init` mounts both images, starts Alpine from
their merged OverlayFS root, and leaves the ext4 container mounted at
`/.k2-slot`. The shared kernel must provide built-in loop, Zstd SquashFS,
OverlayFS, and devtmpfs support.

APK installs and other root filesystem writes persist in the slot's writable
layer across reboots. Replacing the entire slot image also replaces that
layer. The [Platform storage layout](platform-storage.md) keeps printer
settings, calibration and application state on UDISK. A full touchscreen
firmware installation archives and resets the active configuration as
described below.

After booting the assembled firmware, measure the compressed image and
writable capacity on the running system:

```sh
stat -c '%n %s bytes' /.k2-slot/base.squashfs /.k2-slot/writable.ext4
findmnt -n -o FSTYPE /
df -k /
```

The writable image size is a logical size within the outer ext4 container. Use the available space
reported for the merged root to assess how much room APK installs have.
For signed APK builds, pass the platform tree as `--rootfs-tar` and a
numeric-owner tar with `upper/` and an empty private `work/` as `--upper-tar`.
The distribution places installed K2 files and APK state in the upper layer.
The packer requires at least 32 MiB free after seeding it. Developer Boot
omits the overlay archive and starts with an empty upper directory.

Verify the exact assembled payload through the firmware install and reboot
flow before release. A Developer Boot run exercises the slot layout and
writable layer through the one-time boot path.

## Installer handoff

Developer Boot and assembled firmware use one package format and the same
standalone Platform installer. Their root filesystems differ: Developer Boot
contains the development services without the full printer applications;
assembled firmware contains the selected application runtimes and defaults.

| Package entry | Purpose |
| --- | --- |
| `boot.img` | Shared kernel and bootloader-compatible image. |
| `rootfs.ext4` | Slot-sized operating-system payload; the assembled firmware uses the SquashFS/overlay container. |
| `manifest.json` | Firmware identity, supported model, and payload checksums. |
| `k2-install.py` | Standalone A/B installer; no external support directory. |
| `k2-switch.py` | Standalone firmware selector. |
| `k2-cleanup.py` | Explicit, resumable removal of recorded installation files. |
| `README.md` | Installation, switching, and cleanup command pointers. |
| `licenses/` | Files exported from the assembled root filesystem's license collection. |

The Platform archive (`rootfs.tar`) is an assembly input, not this installable
ZIP. The distribution owns component selection and package publication; Platform
owns the [shared installer](../../platform/slot-trial/k2-install.py) and slot
packer. Platform records the managed installation inventory; the owner invokes
cleanup explicitly. See [Installation files and cleanup](../development/installation-files.md)
and the [boot lifecycle](boot-lifecycle.md) and
[distribution assembly procedure](https://github.com/carmanspb/k2-unlocked/blob/develop/packaging/README.md).

## Separate signed maintenance updates

For a signed maintenance update, the
[maintenance runtime preparer](../../platform/update/prepare-maintenance-runtime.py)
and [initramfs packer](../../platform/update/pack-maintenance-initramfs.py)
prepare the runtime and trusted verification inputs. The signed update
workflow has its own handoff and confirmation requirements; it does not
replace the manual A/B installer or the Compatibility Check.

For that workflow, build the final shared kernel with the prepared archive
passed to `--maintenance-initramfs`. Inspect the kernel manifest's
`boot_config` and verify the resolved compression and initramfs source.
Use the same final boot image SHA-256 in the compatibility bundle and
distribution manifest. Before finalizing, verify the `modules.tar`
checksum and matching kernel release.

The distribution's `packaging/prepare_ota.py` validates pinned inputs;
signed payload finalization is a separate step. A checkout containing a
signed finalizer must support the selected shared-kernel manifest and
verify embedded maintenance inputs, boot bytes, and matching modules.
Keep signing keys with the distribution release process.

See the [developer quickstart](../development/getting-started.md) for the
host-only build and artifact checks.

## Touchscreen firmware installer

The [RAM image builder](../../platform/update/pack-firmware-ram.py) packages
a minimal ARM runtime from the target root filesystem. The installer carries
the firmware ZIP digest, kernel release, models and image checksums. Its
first archive entry is the handoff script. K2 System verifies the signed
installer digest before reading that script into private RAM.

The handoff rejects a staged ZIP unless it is a regular file owned by root
with mode `0600` and one link. It checks the digest on the same file descriptor.

The handoff uses the running board's device tree and checks its secure memory
reservations. The installer boots with a standalone RAM root. It reads the
original slot from the kernel command line, verifies both slot identities
and unmounts both slots. After staging the ZIP, the installer needs more
than 348 MiB free on UDISK plus room for the configuration archive. This
leaves a 32 MiB margin after extraction and backup.

Before switching the boot default or writing a slot, the installer archives
`/mnt/UDISK/.k2-unlocked/printer_data/config` into
`config/backups/config-firmware-<UTC>-<random>.tar.gz`. The archive contains
printer and service settings, including calibration files and touchscreen
preferences. The installer excludes prior backups, `.tk` keys and both
`moonraker.secrets` and `.moonraker.secrets`. It verifies the archive contents
and syncs the file and directory before proceeding.

Before writing either image, the installer uses the target release's embedded
`k2-application-settings` helper to apply the same managed settings rules as
Config package updates. It merges the following files into their target
model templates:

- `printer.cfg`: Klipper's saved calibration (`SAVE_CONFIG`).
- `printer-overrides.cfg`: Cartographer, DXC2, and FlowTech hardware selections,
  plus an explicit valid `external_rfid_reader` setting.
- `cartographer.cfg`: The validated probe offsets and mesh bounds as one tuple.

New or invalid managed values keep their shipped defaults. Other custom
settings remain in the verified backup. The updater packer requires the target
helper's managed-settings merge capability and all model templates.

The installer selects Creality as the fallback and verifies that selection.
It writes and reads back the K2 root filesystem first and its boot image
last. This replaces the writable layer without saving a copy. Extra packages
and local changes in that layer are lost.

After both images pass readback, the installer rechecks the archive and
the live file list before installing the merged files. It keeps legacy
touchscreen preferences so the backend can migrate a completed wizard.
The next boot seeds the remaining defaults. Existing backups, excluded secrets,
network settings, and other UDISK data stay in place. If a reset stops partway
through, recover settings from the verified archive. No automatic restore runs.

The trial reuses the MMC one-shot route and device-bound boot journal.
K2 System checks the new boot before restoring the previous default.
If a write fails, use Creality for recovery and keep the staged files.
Do not delete the boot journal or assume the previous K2 image is bootable.

### SSH during a full firmware update

Once the RAM updater verifies UDISK, it tries to reconnect to saved Wi-Fi
in the background. This requires a target image with `k2-network -maintenance`,
the printer's existing SSH credentials and host key, a saved Wi-Fi profile,
and a DHCP lease. The updater starts Dropbear with the usual root login
and forwarding restrictions. It never creates a password or host key.

The install continues offline if setup fails. The upgrade log records
the failed step without network details or command output. On success,
the updater closes SSH sessions before unmounting UDISK. If the installer
stops on an error, SSH remains available for diagnosis if the connection
succeeded. The updater does not open a connection before UDISK verification.

### Sharing the firmware upgrade log

After recovery, share `/mnt/UDISK/K2-upgrade.log` with support. The RAM updater
records elapsed time since kernel startup, boot slot choices, backup and
write checkpoints, and the location and type of any failure. It omits
exception messages, credentials, configuration contents and device identifiers.

The handoff starts a fresh log before loading the kernel. The RAM updater
continues it after verifying UDISK. If the log contains only the first line,
the RAM updater may have stopped before reaching UDISK. Cleanup and APK
updates leave this file in place. The next full firmware upgrade replaces
it. The final trial entry records a one-time boot request. Verify the saved
default after startup separately.
