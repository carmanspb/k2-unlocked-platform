# Build the Platform filesystem

Build the Alpine Linux 3.25.1 ARMv7 base archive on a Linux development host.
The `v3.25` package lock selects the verified base and APKs. The final export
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

## Retain Alpine inputs for repeatable builds

When a change to the Alpine, media runtime or Python build APK lock reaches
`develop`, [Retain Alpine inputs](../../.github/workflows/retain-alpine.yml)
downloads the ARMv7 minirootfs and APKs, checks their SHA-256 values, and
stores them in GitHub Container Registry. The workflow also runs when first
added to `develop`. Check that its registry verification step passes before
promoting the new pins. Keep the package private and retain the tags for
supported builds.

The tag identifies the locked filenames, cache locations and checksums.
To find the snapshot for a checkout, run the following from the repository root.

```sh
key=$(python3 .github/scripts/alpine_inputs.py key)
echo "ghcr.io/carmanspb/k2-unlocked-platform/alpine-inputs:$key"
```

Runtime builds restore these files to `work/ci/downloads/alpine` and
`work/ci/downloads/wheel-apks`, including during a forced rebuild. The
builder still creates fresh wheels and runtime layers on a forced rebuild.
It checks every restored file against the checkout's locks. A missing or
corrupt file in a pulled snapshot fails the build.

If the registry is unavailable, check the workflow warnings. The builder
can still use local files or fetch the exact versions from Alpine. If
Alpine has removed a file, restore registry access or recover the original
bytes from a trusted copy. Rerun the retention job while the pinned files
are available. A checkout with changed pins needs its own snapshot.

Review security updates separately. Upstream package removal alone no
longer requires a Platform update once the snapshot is available.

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

On GitHub Actions, the wheel builder uses Bubblewrap and the host's registered
QEMU ARM interpreter for the toolchain install and all compiler subprocesses.
The disposable root has no network access. It mounts the verified inputs
read-only and writes wheels to a separate directory. The APK bootstrap and
final runtime checks still use PRoot.

To reproduce this path on Ubuntu 26.04, install `bubblewrap` and
`qemu-user-binfmt`. Check that `/proc/sys/fs/binfmt_misc/qemu-arm` is enabled
and its flags include `F`. Add `--bwrap "$(command -v bwrap)"` to the command
above. Without that option the local builder uses PRoot.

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

## Runtime image contents

The build target retains dependency headers and build inputs for the wheel
builder. Exported images contain runtime programs, shared libraries, Python
source and runtime bytecode, required data, package-management metadata, service
configuration, and license notices.

The shared [content policy](../../platform/build/support/runtime_contents.py)
excludes dependency test and benchmark directories, standard-library tests,
development headers, typing stubs, static/object libraries, debug symbols, and virtual-environment
build leftovers. Public runtime modules such as `numpy.testing`, Python's
`unittest`, and ordinary dependency bytecode remain available. The export
manifest lists omitted paths under `removed_runtime_files`.

`export_tar()` applies this policy to each derived filesystem layer. The Alpine
builder extracts its filtered archive and repeats the ARM runtime probes
before publishing it. The artifact-build
workflow checks all three released layers, including restored cache artifacts.
The policy is part of each runtime layer's CI fingerprint, so changing its rules
invalidates those cached archives:

```sh
python3 platform/validate/runtime-archive.py \
  platform/artifacts/<version>/platform/rootfs.tar
```

A rejected path identifies content to inspect in the owning dependency or
export rule. Keep functional import, native-library, and application checks
alongside the content check; a smaller archive alone does not establish a
working runtime. Filtering does not rewrite Alpine packages or their inventory.
An explicit APK reinstall or upgrade can restore the package's original files
in the writable layer.

## Build the Platform archive

Derive Linux base from the verified Alpine archive, then build Platform.

```sh
python3 platform/build/build-linux-base.py
python3 platform/build/build-platform.py --cc "$ARM_MUSL_CC"
```

Each stage writes `rootfs.tar` and `manifest.json` under
`platform/artifacts/<platform-version>/`. The builders accept
`--artifacts-root` when you need a separate output location.

| Folder | Contents |
| --- | --- |
| `alpine/` | Locked Alpine packages and prebuilt Python environments |
| `linux-base/` | Alpine with packaged OpenRC boot and networking services |
| `platform/` | Linux base with board configuration and boot utilities for firmware assembly |

## Network startup

Linux base installs `k2-wifi-ready` under `/etc/network/if-pre-up.d/`.
The pinned ifupdown-ng version runs these hooks after its Wi-Fi pre-up
executor starts `wpa_supplicant`, before its DHCP executor runs.

For an interface configured with `wifi-config-path` or `wifi-psk`, the hook
waits up to 30 seconds for `wpa_state=COMPLETED`. Status queries are bounded
by the remaining wait, and the deadline uses uptime rather than the wall
clock. If association is still pending, startup continues and the normal
supplicant and DHCP background retries remain active. No credentials or
access-point details are printed.

Ethernet bypasses this wait and keeps its packaged DHCP behavior. The hook
does not require Ethernet to be connected for Wi-Fi to start. It is included
in the Linux base build inputs so changes invalidate that layer's cached
artifact.

Normal firmware and Developer Boot use ordering rather than a hard dependency
from Alpine networking to network preparation. Their `start_pre` hook runs
`/usr/libexec/k2-unlocked/network-ready`, which requires successful preparation,
a protected nonempty runtime profile, and a parseable automatic interface list.
The check does not start services or configure interfaces. A failed check stops
networking startup; it does not report an unprepared configuration as ready.

Qualify network startup with Wi-Fi only, Ethernet only, and both connected.
Also check an unavailable access point: startup must continue after the
bounded wait, and Wi-Fi must recover when the access point returns.

## Build Developer Boot

Build Developer Boot locally when you need a printer trial. The builder
takes a Platform archive, a verified ARMv7 Platform Services package, and
the shared kernel artifact directory. It selects the splash and developer
services before creating the slot image. Platform CI builds the reusable
inputs.

Set `KERNEL_ARTIFACT_DIR` to the kernel artifact directory containing
`manifest.json`. See the [kernel build guide](kernel-build.md) to build it.

Download the ARMv7 package using GitHub CLI and verify it against the
[Platform Services lock](../../platform/rootfs/profiles/system/platform-services.lock.json).
A saved copy with the same checksum also works.

```sh
lock=platform/rootfs/profiles/system/platform-services.lock.json
gh run download "$(jq -er .run_id "$lock")" \
  --repo carmanspb/k2-unlocked-platform-services \
  --name k2-platform-services-linux-armv7 --dir work/platform-services
SERVICES_PACKAGE=work/platform-services/k2-platform-services-linux-armv7.tar.gz
printf '%s  %s\n' "$(jq -er .sha256 "$lock")" "$SERVICES_PACKAGE" | sha256sum -c -
```

The default ext4 build uses `mke2fs` and `e2fsck`.

```sh
python3 platform/build/build-developer-boot.py --kernel "$KERNEL_ARTIFACT_DIR" \
  --services-package "$SERVICES_PACKAGE"
```

For the SquashFS variant, also install `sqfstar` and `debugfs`, and set
`ARM_MUSL_CC` to
the ARM musl compiler. Use a shared kernel with built-in loop, Zstd SquashFS,
OverlayFS, and devtmpfs support.

```sh
python3 platform/build/build-developer-boot.py --kernel "$KERNEL_ARTIFACT_DIR" \
  --services-package "$SERVICES_PACKAGE" --squashfs --cc "$ARM_MUSL_CC"
```

Both ZIPs are written to `platform/artifacts/<platform-version>/developer-boot/`.
The SquashFS ZIP has `-squashfs` in its filename. Its 300 MiB rootfs slot image
contains a read-only SquashFS base and a dynamically sized ext4 image for
the writable layer. Alpine sees their merged root
through OverlayFS. APK files and its database persist in that slot's
writable layer across reboots. Writing a full replacement slot image
replaces the writable layer along with the compressed base.

### Install or try Developer Boot

The ZIP contains `boot.img`, `rootfs.ext4`, `manifest.json`,
`k2-install.py`, `k2-switch.py`, `k2-cleanup.py`, `README.md`, and the firmware license collection in
`licenses/`. There is no external installer support directory.

Unpack the package into the private
`/mnt/UDISK/k2-unlocked/installation/package` directory. From that directory, as
root, run:

```sh
python3 k2-install.py --help
chmod 600 boot.img rootfs.ext4
python3 k2-install.py --boot-once
```

The installer requires the payload files to be owned by the invoking root user
and have mode `0600`. It verifies their manifest hashes, replaces only the
inactive slot, and requests one boot into that slot without changing the configured default.
Ethernet-only installation does not require a Wi-Fi connection or radio.
When stock Wi-Fi is associated, the installer captures that connection
independently of installed radio firmware. See [Developer Boot Wi-Fi staging](../architecture/platform-storage.md#developer-boot-wi-fi-staging)
for the private profile, runtime consumer, and cleanup contract.
After reviewing the trial, use the [standalone slot switcher](../architecture/boot-lifecycle.md#manual-installation-and-slot-selection)
to choose the default slot. The switcher leaves both slot images in place.
After an interactive selection, choose **1. Reboot now** or **2. Reboot later**.
Ctrl+C or closed input exits without rebooting; the selected default stays saved.
Noninteractive calls do not prompt or reboot.
Use `--install` to write the inactive slot, make it the default, and reboot
without a trial. If the running slot differs from the default, switch to it and reboot,
or return to the default before installing another image.

The one-time handler uses the qualified MMC template and normal boot command;
the image supplies the init entry. The candidate pair is selected only in
bootloader memory, while the saved default stays unchanged. The installer checks
the legacy RTC arming interface before trial payload writes; the read-only NVMEM
fallback does not provide an arming interface. See the
[boot lifecycle](../architecture/boot-lifecycle.md) for request consumption and
cleanup ownership. After accepting and normally booting the installed default,
use the [explicit installation cleanup](installation-files.md#explicit-cleanup)
to remove the downloads. No startup service performs this deletion.

For Developer Boot, inspect `/run/k2-boot-once.json` after confirmation runs and
copy it before rebooting. A matching startup report does not qualify permanent
boot. Use the [validation guide](kernel-validation.md) for the remaining checks.

The installer doesn't back up or restore the overwritten slot. The separate
Compatibility Check retains its diagnostic recovery procedure.

### Build Developer Boot with a startup report

Use `--startup-report` when you need to diagnose startup without a working
SSH connection. This optional persistent diagnostic collector is separate from
the temporary `/run/k2-boot-once.json` argument and handler-cleanup report.
It does not change slot selection or make the trial permanent.
Reuse the verified Platform archive, services package, and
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

Set `DEVELOPER_BOOT_ZIP` to the ZIP you built. Compare its manifest digest
with the package lock. The command prints `true` on a match.

```sh
lock=platform/rootfs/profiles/system/platform-services.lock.json
expected=$(jq -er .sha256 "$lock")
unzip -p "$DEVELOPER_BOOT_ZIP" manifest.json |
  jq -e --arg digest "$expected" '.platform_services_sha256 == $digest'
```

### SquashFS slot packer

The standalone packer takes a complete root filesystem tar after assembly
has added its applications, dependencies, and modules. Run it with an
ARM musl compiler and the `sqfstar`, `mke2fs`, `debugfs`, and `e2fsck` host tools.

```sh
python3 platform/build/build-slot-rootfs.py \
  --rootfs-tar "$ASSEMBLED_ROOTFS_TAR" --output "$SLOT_IMAGE" --cc "$ARM_MUSL_CC"
```

The packer writes the slot image and prints its layout and image sizes as
JSON. The Platform archive remains the input to firmware assembly. See the
[firmware assembly contract](../architecture/firmware-assembly.md#squashfs-root-slot)
for how assembly uses the slot image. For a printer trial, follow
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
| Platform version only | Reuse the verified Alpine and Linux-base archives. | Stamp and build the final Platform rootfs for the selected version. |
| Developer Boot services package pin | Developer Boot using the existing Platform archive | Local Developer Boot image |

The CI coordinator can recover the Alpine and Linux-base tar files from an
exact input cache or a previous successful workflow artifact. It verifies
their original build receipts and preserves their bytes and source revision.
Each version directory still has its own manifest with the selected Platform
version and the original tar checksum. Explicitly versioned local builds
embed their identity in the filesystem and keep separate artifacts.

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


## USB storage and initial time zone

The base includes the pinned `dosfstools` package (`mkfs.fat`), `blkid`, mount
utilities, and `tzdata`. Image assembly creates `/mnt/exUDISK`, seeds
`/etc/timezone` with `Etc/UTC`, and links `/etc/localtime` to the matching TZif
file. Runtime time-zone changes use the installed slot's writable OverlayFS
layer; this image-assembly seed is not reapplied at startup.

K2 System owns automatic USB mounting in the assembled image. Device-node
creation by mdev alone is not a mount policy. Select a Platform Services build
with the USB startup/uevent mount lifecycle; the existing services artifact pin
must be updated after that build is available. The base package changes alone
do not establish a working USB flow. The selected touchscreen must also route
USB and time-zone changes through the local K2 System API.

Follow [Validate USB storage](usb-storage.md) for the on-printer checks. Host
unit tests, ARM cross-compilation, and formatter execution on a disposable image
file do not validate a physical USB controller or hotplug behavior.
