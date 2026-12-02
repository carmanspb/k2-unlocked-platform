# Building the K2 kernel

Build the shared Linux 6.18.66 image and matching modules for K2 Plus and K2 Pro.
The build needs only the pinned Linux source and the inputs below. Base K2 is
outside this build target.

Successful compilation establishes source and link compatibility, not physical board
operation. When changing the kernel version, retain the previous artifacts for
comparison, rebuild matching modules and compare the configurations and device trees.
Hardware results belong to the exact candidate tested.

For release names and local release preparation, see [Choosing versions and preparing
releases](platform-versioning.md). The [build identity
design](../architecture/build-versioning.md) explains the corresponding builder and
runtime interfaces.

## Build inputs

| Input | Reference |
| --- | --- |
| Linux source | [Linux 6.18.66 archive](https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.18.66.tar.xz), SHA-256 `ec20b4abccab56c0656ae93aa869d650b3436edb6a88cf557b66fb44911811a9` |
| Configuration | `kernel/configs/k2_defconfig`, normalized for the pinned upstream Linux source |
| Board descriptions | `kernel/dts/`, standalone Plus and Pro device trees with labeled providers |
| Board drivers | `kernel/drivers/`, panel, shared PWM and CPU-bin integration |

The shared image embeds both device trees. The ARM decompressor selects the
Pro tree using the incoming Pro board compatibility string or the stock Pro
panel identifier. It preserves bootloader boot arguments and initrd addresses.
The Plus tree is the default. Compatibility checks need to confirm the printer
model and board inputs before using the image.

The watchdog driver uses the active tree. K2 Plus uses watchdog-first restart
and K2 Pro keeps firmware-first restart.

| Build profile | Accepted models | Trial scope |
| --- | --- | --- |
| `standard` | K2 Plus, K2 Pro | Platform build input; not an installable firmware or recovery qualification. |
| `diagnostic` | K2 Plus, K2 Pro | Restricted initramfs; qualify board support and recovery separately. |
| `minimal-ssh` | K2 Plus | External-root trial; the paired backend requires the qualified A-default layout. |
| `--peripheral-drivers` | K2 Plus diagnostic/minimal profiles | Explicit opt-in for display, input and camera checks. |

See [model-specific qualification](kernel-validation.md#model-specific-qualification)
before extending a trial backend to another model or board revision.

Panel command data includes 39 Plus rows and 49 Pro transactions, including delays.
Tests verify serialized counts, little-endian 16-bit delays and payloads against pinned
hashes. Shutdown follows the DRM panel lifecycle and requires hardware validation for
each profile.

The kernel integration files carry GPL-2.0-only SPDX identifiers. Retain license notices
and the project acknowledgments when distributing sources.

For the initial boot profile with persistent logging, see the [diagnostic image
guide](diagnostic-image.md).

## Prerequisites and build command

Use a Linux host with Python 3.12 or newer, GNU make, GNU patch, an ARM hard-float cross
compiler, binutils, a host C compiler, flex, bison, bc, OpenSSL development headers,
libelf development headers and the host kmod `depmod` tool. Pin the ARM toolchain
version when comparing binary hashes; the script records the compiler version and fixes
kernel build user, host and timestamp.

Download the source archive from kernel.org and verify its checksum against kernel.org's
signed checksum list. The build command also checks the pinned archive digest before
extracting or modifying anything:

```sh
mkdir -p work/downloads
curl --fail --location --output work/downloads/linux-6.18.66.tar.xz \
  https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.18.66.tar.xz
python3 kernel/build/build-kernel.py \
  --source-archive work/downloads/linux-6.18.66.tar.xz \
  --shared --output work/kernel-build --jobs 4
```

Add `--reuse` to reuse a build directory created by this script. The builder
writes the shared outputs to `work/kernel-build/artifacts/shared/`.

| File | Purpose |
| --- | --- |
| `6.18.66-k2unlocked-0.1.0.img` | Stock-format kernel image with both device trees and padding for the 16 MiB slot. The release comes from `kernel/VERSION`. |
| `modules.tar` | Loadable modules and depmod metadata for the exact kernel release. |
| `kernel.config` | Resolved kernel configuration. |
| `manifest.json` | Models, kernel release, build provenance and artifact hashes. |

For a signed firmware candidate, supply the reviewed maintenance archive with
`--maintenance-initramfs /path/to/maintenance.cpio` during this build. Use that
same build directory to prepare the compatibility bundle. Early boot sends an
explicit compatibility request to the read-only trial root and handles normal
firmware and maintenance requests through their existing paths. The firmware
finalizer checks the image, modules, initramfs, and installed verification inputs
against the candidate manifest.

Pass this directory to `compatibility-check/build/release-package.py --kernel` to
include the exact image in an offline compatibility bundle. Firmware packaging
uses the same file as its boot payload. The output is a kernel slot image.
Creality and K2 Unlocked update packages also require a root filesystem and
their respective installer structure.

With Unicorn installed on the build host, check the compiled ARM selector using
modeled stock boot arguments for both boards:

```sh
python3 kernel/tests/audit-shared-boot.py \
  --image work/kernel-build/artifacts/shared/6.18.66-k2unlocked-0.1.0.img \
  --compressed-elf work/kernel-build/build/arch/arm/boot/compressed/vmlinux
```

The audit ends at device-tree selection. Physical boot and stock recovery are
checked separately on each model.

The explicit `--model k2-plus` and `--model k2-pro` options remain available for
model-specific development profiles.

## Board behavior

- The PWM driver uses the named module and bus clocks. It preserves pair clock selection and unrelated channels, changes only a requested channel's enable/gate bits and never resets the controller to disable a channel. It rejects unsupported clock sources and changes to the timing or polarity of an already running channel. Channels 5 and 7 serve the backlight and CPU regulator in the board descriptions.
- CPU frequency initialization reads the speed and bin NVMEM cells without writing them. The speed cell spans 16 bytes; selection uses its first little-endian word. Speed `0x6000` selects profile 0; otherwise bin bits `0xe000` select profile 2, or profile 1 when clear. Voltages and supported frequencies come from the selected tree. Read errors defer or stop initialization rather than inventing a profile.
- The Plus panel uses RGB output with GPIO serial initialization. The Pro panel uses two-lane MIPI DSI. Both use their own timing, supply and reset definitions.

The baseline retains broad reference-kernel options to reduce unrelated changes. Driver
trimming and performance tuning require measured validation rather than assuming a
smaller configuration will be faster.

## Firmware and root filesystem contract

Load firmware from the K2 Unlocked root filesystem. The standard and minimal SSH
profiles package the Broadcom wireless stack as modules, so firmware and board settings
can be prepared before radio probing. Install the matching `modules.tar` and preserve
its release directory and depmod metadata. Module artifacts from a different kernel
build are not interchangeable.

The standard profile supports Zstandard-compressed firmware, as used by Alpine's
firmware packages. The composed root filesystem must supply compatible Broadcom
firmware, K2-specific NVRAM and regulatory data for BCM43456 variants. A matching chip
number does not establish that another board's NVRAM is safe to use. Retain firmware
license notices and provenance; keep per-printer MAC addresses, credentials and account
data out of generic images. Runtime identity must come from the individual printer's
preserved storage. See the [network integration contract](platform-networking.md).

The normal Alpine profile uses its packaged mdev OpenRC service. The standard kernel
enables `CONFIG_UEVENT_HELPER` with an empty initial helper path so that service can
register `/sbin/mdev` for hotplug events. Do not assume devtmpfs alone provides mdev's
device permissions or firmware/event handling. The restricted kernel-test userspace
retains its separate startup contract.

The reference configuration also enabled an out-of-tree AIC8800 stack that upstream
Linux does not provide. This integration does not include that stack or its firmware. An
AIC-equipped board therefore requires a separate driver/firmware work item before
networking can be considered supported. Do not assume a Broadcom result covers every
hardware revision.

## Checking the build before a printer trial

Run the host regression suite:

```sh
python3 -m unittest discover -s tests -v
```

Before a hardware trial, review the complete enabled-device bindings, voltage/frequency
tables, pin ownership, thermal behavior, storage geometry and boot-image format against
the target board. Qualify a bounded log-retrieval path and a recovery method for that
exact board. The user-facing kernel-test workflow does not require a USB or serial
cable. CPU regulator PWM and display initialization require electrical and runtime
checks; compilation and reference binary behavior cannot replace them.

A hardware trial must keep a known working boot path and preserve
bootloader/environment, partition metadata, factory identity, calibration, user data and
account-related state. Do not package reference NVMEM values, MAC addresses, serial
numbers, tokens or account files. This build neither reads nor replaces those printer
files. Preserving them during installation is a separate installer obligation.

Creality documents [K2 Plus mainboard USB
flashing](https://wiki.creality.com/en/k2-flagship-series/k2-plus/firmware-flashing).
The procedure needs a suitable vendor programming image and USB access; its erase
options can affect user data. Offline checks cannot establish USB recovery or guarantee
restoration of identity or calibration. Restoring a stock root filesystem alone does not
verify complete rollback.

## D1 Ethernet reference clock

The board integration applies a two-patch series from `kernel/patches/`. The D1 MAC can
optionally consume its existing `ephy` clock before MAC/MDIO probe. Device-managed clock
acquisition releases it on probe failure or unbind. The change does not set clock rates
or change the CPU, regulator or actuator configuration. Other MAC variants retain their
clock limits.

The staging script checks the entire series before writing and rejects changed contexts
or a partially applied series. Build manifests include the patch hashes. Kernel
compilation and patch style checks complement the source-integration tests.

For binding checks, install `dtschema` in a local development environment, then run
these commands against the staged source:

```sh
dt-doc-validate "$LINUX_SOURCE/Documentation/devicetree/bindings/net/allwinner,sun8i-a83t-emac.yaml"
dt-mk-schema -j -u -o work/emac-binding.json \
  "$LINUX_SOURCE/Documentation/devicetree/bindings/net/allwinner,sun8i-a83t-emac.yaml"
python3 compatibility-check/build/check-emac-binding.py --schema work/emac-binding.json
```

The clock-contract check covers optional and enabled D1 reference clocks, rejects
mismatched names, and preserves A64 and A523 behavior. It consumes the processed schema
so inferred tuple lengths are checked.

Full validation of the Ethernet node also exposes legacy `allwinner,sid-chipid` cell
naming and an external-PHY LED property that upstream bindings reject. Those properties
are unchanged by this clock patch. Validate those properties separately; the
clock-contract check cannot establish that the complete node or board meets upstream
schemas.
