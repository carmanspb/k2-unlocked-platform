# Build the Platform filesystem

Build the ARMv7 base archive on a Linux development host. The final export
contains prebuilt dependency environments for Klipper and Moonraker.
Firmware assembly supplies the application files.

## Before you begin

On Ubuntu, install the host utilities.

```sh
sudo apt-get update
sudo apt-get install -y python3 proot qemu-user-static curl xz-utils e2fsprogs
```

Use Python 3.12 or newer. PRoot needs permission to trace local processes.
On an x86-64 Linux host, use the Bootlin ARMv7 hard-float musl toolchain
selected by the [Buildroot profile](../../platform/rootfs/profiles/kernel-test/defconfig).
An existing toolchain with the same target can supply `ARM_MUSL_CC` instead.

```sh
toolchain=armv7-eabihf--musl--stable-2024.05-1
mkdir -p work/cache work/toolchain
curl -fL "https://toolchains.bootlin.com/downloads/releases/toolchains/armv7-eabihf/tarballs/$toolchain.tar.xz" \
  -o "work/cache/$toolchain.tar.xz"
printf '%s  %s\n' 5b34157a4c9f53064002f12f57c42836cd551c591a4be6a99b3ee201add506aa \
  "work/cache/$toolchain.tar.xz" | sha256sum -c - &&
  tar -xJf "work/cache/$toolchain.tar.xz" -C work/toolchain
ARM_MUSL_CC="$PWD/work/toolchain/$toolchain/bin/arm-buildroot-linux-musleabihf-gcc"
```

Run these checks from the repository root before starting the build.

```sh
python3 --version
PROOT=$(command -v proot)
QEMU_ARM=$(command -v qemu-arm-static)
ARM_MUSL_CC=${ARM_MUSL_CC:-$(command -v arm-linux-musleabihf-gcc)}
test -x "$PROOT" && test -x "$QEMU_ARM" && test -x "$ARM_MUSL_CC"
"$ARM_MUSL_CC" -dumpmachine
```

The compiler target should start with `arm` and end with
`musleabihf`. Use fresh output directories for each build.

## Build the APK-only target

The builder downloads and verifies the files in
[`alpine.lock.json`](../../platform/rootfs/profiles/system/alpine.lock.json)
when you add `--fetch`. Omit that flag when the cache is already populated
and you want the build to stay offline.

```sh
python3 platform/build/build-alpine.py \
  --cache work/cache/alpine --fetch --output work/alpine-bootstrap \
  --proot "$PROOT" --qemu "$QEMU_ARM"
```

Use `work/alpine-bootstrap/target/` as the input to the next step. This
bootstrap build has no component virtual environments.

## Prepare the wheelhouse

The wheel builder's `--fetch` flag fills the build APK and Python
caches from the URLs and checksums in
[`python-build-apks.lock.json`](../../platform/rootfs/profiles/system/python-build-apks.lock.json)
and [`python-inputs.lock.json`](../../platform/rootfs/profiles/system/python-inputs.lock.json).
Omit it to use a populated cache offline. If an upstream file has moved,
use a retained copy that matches the lock or review a lock update.

```sh
python3 platform/build/build-component-wheels.py \
  --fetch --base-target work/alpine-bootstrap/target \
  --apk-cache work/cache/wheel-apks --python-cache work/cache/python-inputs \
  --output work/component-wheels --proot "$PROOT" --qemu "$QEMU_ARM"
```

The command builds source wheels inside the emulated Alpine target using
its Python 3.14. See [Python runtime](python-runtime.md) for the optional
cross-build path.

## Build the Alpine archive

```sh
python3 platform/build/build-alpine.py \
  --cache work/cache/alpine --output work/alpine \
  --proot "$PROOT" --qemu "$QEMU_ARM" \
  --wheelhouse work/component-wheels/wheels
```

The Alpine stage checks package versions, Python imports and native libraries,
the camera codec, nginx, and `taskset` in ARM emulation.

## Build the Platform archive

Install GitHub CLI (`gh`), `jq`, and `unzip` before using the commands in
this section. Sign in to GitHub CLI to download the workflow artifact.

1. Download the ARMv7 package from the run recorded in the
   [Platform Services lock](../../platform/rootfs/profiles/system/platform-services.lock.json).
   From the repository root, use an authenticated GitHub CLI and `jq`.

   ```sh
   lock=platform/rootfs/profiles/system/platform-services.lock.json
   gh run download "$(jq -er .run_id "$lock")" \
     --repo carmanspb/k2-unlocked-platform-services \
     --name k2-platform-services-linux-armv7 --dir work/platform-services
   SERVICES_PACKAGE=work/platform-services/k2-platform-services-linux-armv7.tar.gz
   printf '%s  %s\n' "$(jq -er .sha256 "$lock")" "$SERVICES_PACKAGE" | sha256sum -c -
   ```

   If the workflow artifact is unavailable, use a saved copy that matches
   the locked digest. If no matching copy is available, update the lock to
   a reviewed successful build before continuing.

2. Derive Linux base from the verified Alpine archive, then build Platform.

   ```sh
   python3 platform/build/build-linux-base.py
   python3 platform/build/build-platform.py \
     --services-package "$SERVICES_PACKAGE" --cc "$ARM_MUSL_CC"
   ```

Each stage writes `rootfs.tar` and `manifest.json` under
`platform/artifacts/<platform-version>/`. The builders accept
`--artifacts-root` when you need a separate output location.

| Folder | Contents |
| --- | --- |
| `alpine/` | Locked Alpine packages and prebuilt Python environments |
| `linux-base/` | Alpine with packaged OpenRC boot and networking services |
| `platform/` | Linux base with the K2 splash and boot integration for firmware assembly |

## Build Developer Boot

Build the Developer Boot ZIP from the Platform archive, the same services
package, and a shared kernel. The builder adds the Developer Boot services
before it creates the slot image. Set `KERNEL_ARTIFACT_DIR` to the shared
kernel artifact directory containing `manifest.json`. If you need to build
the kernel first, see the [shared kernel build guide](kernel-build.md).

The default ext4 build uses `mke2fs` and `e2fsck`.

```sh
python3 platform/build/build-developer-boot.py --kernel "$KERNEL_ARTIFACT_DIR" \
  --services-package "$SERVICES_PACKAGE"
```

For the SquashFS variant, also install `sqfstar` and set `ARM_MUSL_CC` to
the ARM musl compiler. Use a shared kernel with built-in loop, Zstd SquashFS,
OverlayFS, and devtmpfs support.

```sh
python3 platform/build/build-developer-boot.py --kernel "$KERNEL_ARTIFACT_DIR" \
  --services-package "$SERVICES_PACKAGE" --squashfs --cc "$ARM_MUSL_CC"
```

Both ZIPs are written to `platform/artifacts/<platform-version>/developer-boot/`.
The SquashFS ZIP has `-squashfs` in its filename. Its 300 MiB rootfs slot image
contains a read-only SquashFS base and a 128 MiB ext4 image for the writable
layer. Alpine sees their merged root
through OverlayFS. APK files and its database persist in that slot's
writable layer across reboots. Writing a full replacement slot image
replaces the writable layer along with the compressed base.

### Reboot an already-staged Developer Boot slot

After returning to the default firmware and completing the previous trial's
cleanup, use the updated staging tool with the original reviewed image
directory and its manifest SHA-256. This requires `debugfs` and `e2fsck` on the
firmware running the staging tool for changed SquashFS overlay verification.
If either utility is unavailable, only a byte-matching slot image is accepted. The
tool doesn't install missing utilities or repair filesystems automatically.

From the unpacked image directory, with physical trial authorization, run:

```sh
python3 stage-once.py --boot-staged . --sha256 MANIFEST_SHA256
```

Replace `MANIFEST_SHA256` with the reviewed SHA-256 of `minimal-image.json`.

The tool verifies the complete kernel image and the immutable SquashFS base
and slot init separately. It checks both ext4 filesystems and validates the
container and overlay layout without mounting or writing the inactive slot.
The anonymous temporary verification files use space on the verified UDISK
partition and are released automatically. Valid changes inside the writable
overlay are allowed; filesystem inconsistencies or mismatched immutable
components stop the trial before it is armed. This is a filesystem integrity
check, not an authenticity check of every file inside the mutable overlay.

Older SquashFS bundles without component digests can use the updated
`stage-once.py` and `support/slot_integrity.py` with their original reviewed
image and manifest; the tool derives the immutable digests from that image.
The fully writable ext4 variant continues to require an exact image hash or
a separately reviewed snapshot.

### Build Developer Boot with a startup report

Use `--startup-report` when you need to diagnose startup without a working
SSH connection. Reuse the verified Platform archive, services package, and
shared kernel. From the repository root, run the ext4 diagnostic build.

```sh
python3 platform/build/build-developer-boot.py \
  --kernel "$KERNEL_ARTIFACT_DIR" --services-package "$SERVICES_PACKAGE" \
  --startup-report
```

The ZIP name includes `-startup-report`. To collect the same report with a
SquashFS slot, also pass `--squashfs --cc "$ARM_MUSL_CC"` and install the
SquashFS host tools described in the previous section. If the Platform
archive is in a custom output directory, pass the same `--artifacts-root`
used to build it.

Stage the ZIP using the normal one-time Developer Boot procedure. After
verifying storage and protecting the default slot, the collector starts
independently of networking and Dropbear. It samples OpenRC status, Wi-Fi
association, interface addresses, and the port 22 listener about every
10 seconds for two minutes. It records selected error markers and keeps
the full OpenRC log in RAM.

Read `/mnt/UDISK/.k2-developer-report.*/startup.txt` during the trial or after
returning to Creality. Choose the report directory for the trial you ran.
The file is root-readable only. Remove interface addresses before sharing
the report outside the printer's support group.

### Verify the services package digest

Set `ARTIFACT_DIR` to the versioned build output directory and
`DEVELOPER_BOOT_ZIP` to the ZIP you built. Compare both manifest fields
against the package lock. Each `jq` command prints `true` on a match.

```sh
lock=platform/rootfs/profiles/system/platform-services.lock.json
expected=$(jq -er .sha256 "$lock")
jq -e --arg digest "$expected" '.platform_services_sha256 == $digest' \
  "$ARTIFACT_DIR/platform/manifest.json"
unzip -p "$DEVELOPER_BOOT_ZIP" minimal-image.json |
  jq -e --arg digest "$expected" '.platform_services_sha256 == $digest'
```

### SquashFS slot packer

The standalone packer takes a complete root filesystem tar after assembly
has added its applications, dependencies, and modules. Run it with an
ARM musl compiler and the `sqfstar`, `mke2fs`, and `e2fsck` host tools.

```sh
python3 platform/build/build-slot-rootfs.py \
  --rootfs-tar "$ASSEMBLED_ROOTFS_TAR" --output "$SLOT_IMAGE" --cc "$ARM_MUSL_CC"
```

The packer writes the slot image and prints its layout and image sizes as
JSON. The Platform archive remains the input to firmware assembly. See the
[firmware assembly contract](../architecture/firmware-assembly.md#squashfs-root-slot)
for how assembly uses the slot image. Release CI
uses the default ext4 Developer Boot format. For a printer trial, follow
[hardware validation](kernel-validation.md#developer-base-image-boot).

### UDISK mount

Alpine's OpenRC `localmount` mounts the ext4 partition labeled `UDISK` at
`/mnt/UDISK` using `/etc/fstab`. Linux base, Platform, and Developer Boot
inherit the same entry. It uses the shared GPT partition label on both slots.
If UDISK is absent, the base system can still boot. Code that uses printer
data must verify the mount before writing to it.

## Rebuild after a change

| Change | Start with | Rebuild next |
| --- | --- | --- |
| Alpine APK lock or Python dependencies | Alpine. Rebuild the wheelhouse when Python inputs or the wheel build environment change. | Linux base, Platform, then Developer Boot |
| Common boot configuration or base networking | Linux base using the existing Alpine archive | Platform, then Developer Boot |
| Platform Services package pin | Platform using the existing Linux base archive | Developer Boot using the new Platform archive and the same services package |

Builders require fresh destination directories. Move aside the affected
output and its downstream outputs before rebuilding. For a separate build,
use the same `--artifacts-root` at each stage.

## Verify the archives

From the repository root, check the profile, version, and checksum of each
archive. The command also verifies the checksum link to the parent archive.

```sh
python3 - <<'PY'
import sys

sys.path.insert(0, 'platform/build/support')
from rootfs_layers import artifact_root, read_rootfs, release_version

root = artifact_root()
parent = None
for layer, profile in (
    ('alpine', 'k2-alpine'),
    ('linux-base', 'k2-linux-base'),
    ('platform', 'k2-base-system'),
):
    _, manifest = read_rootfs(root / layer, profile, release_version())
    if parent is not None and manifest['parent_rootfs_sha256'] != parent:
        raise SystemExit(f'{layer} parent checksum differs')
    parent = manifest['artifacts']['rootfs.tar']['sha256']
    print(f'{layer}: verified')
PY
```

For a custom artifact root, pass its directory as a `Path` to
`artifact_root()`. Use `tar -tvf` to inspect archive permissions, Python
environment paths, and OpenRC runlevel links.

- The Alpine build checks the locked package inventory, Python imports and
  native library loading, nginx, FFmpeg, and `/usr/bin/taskset`.
- Linux base enables Alpine’s packaged boot and networking services.
- Check the Platform archive’s OpenRC runlevel links for the services enabled
  by that build. See [Platform services](platform-services.md) for the intended
  service selection.

The Alpine checks run ARM userspace in emulation. A VM boot checks startup
and runtime behavior with virtual devices.
