# Experimental kernel build

The build uses upstream Linux 6.18.66 with K2 board integration maintained in this repository. It produces a kernel and a separate device tree for either K2 Plus or K2 Pro. It does not depend on a stock Creality root filesystem.

A successful build establishes that the sources compile and link. It does not establish that the kernel boots, controls CPU voltage correctly or operates the printer safely. Base K2 hardware is outside this build's scope.

A kernel-version change invalidates earlier module, image and hardware
qualification. Keep the previous build as a comparison baseline, rebuild all
matching modules and trial artifacts, and review configuration and device-tree
differences. Never relabel an older recovery proof or compatibility result as
qualification for the new candidate. Host builds and emulation precede any
separately authorized printer trial.

For release names and local release preparation, see
[Choosing versions and preparing releases](platform-versioning.md). The
[build identity design](../architecture/build-versioning.md) describes the
corresponding builder and runtime interfaces.

## Build inputs

| Input | Reference |
| --- | --- |
| Linux source | [Linux 6.18.66 archive](https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.18.66.tar.xz), SHA-256 `ec20b4abccab56c0656ae93aa869d650b3436edb6a88cf557b66fb44911811a9` |
| Configuration | `kernel/configs/k2_defconfig`, normalized for the pinned upstream Linux source |
| Board descriptions | `kernel/dts/`, standalone Plus and Pro device trees with labeled providers |
| Board drivers | `kernel/drivers/`, panel, shared PWM and CPU-bin integration |

Build-time model selection chooses the standalone Plus or Pro device tree. Numeric phandles have labels so the trees compile without unresolved provider warnings. Automatic board detection is not implemented.

The standard Plus and Pro profiles use the same kernel configuration and
board-support implementation. With the same build inputs, their `zImage` and
module package can be shared; their DTBs and combined `zImage-dtb` files cannot.
The model-specific tree selects hardware such as the RGB Plus panel or DSI Pro
panel. Keep the model and hashes in each artifact manifest.

| Build profile | Accepted models | Trial scope |
| --- | --- | --- |
| `standard` | K2 Plus, K2 Pro | Platform build input; not an installable firmware or recovery qualification. |
| `diagnostic` | K2 Plus, K2 Pro | Restricted initramfs; qualify board support and recovery separately. |
| `minimal-ssh` | K2 Plus | External-root trial; the paired backend requires the qualified A-default layout. |
| `--peripheral-drivers` | K2 Plus diagnostic/minimal profiles | Explicit opt-in for display, input and camera checks. |

See [model-specific qualification](kernel-validation.md#model-specific-qualification)
before extending a trial backend to another model or board revision.

Panel command data includes 39 Plus rows and 49 Pro transactions, including delays. Tests verify serialized counts, little-endian 16-bit delays and payloads against pinned hashes. Shutdown follows the DRM panel lifecycle and requires hardware validation for each profile.

The kernel integration files carry GPL-2.0-only SPDX identifiers. Retain license notices and the project acknowledgments when distributing sources.

For the initial boot profile with persistent logging, see the [diagnostic image guide](diagnostic-image.md).

## Build

Use a Linux host with Python 3.12 or newer, GNU make, GNU patch, an ARM hard-float cross compiler, binutils, a host C compiler, flex, bison, bc, OpenSSL development headers, libelf development headers and the host kmod `depmod` tool. Pin the ARM toolchain version when comparing binary hashes; the script records the compiler version and fixes kernel build user, host and timestamp.

Download the source archive from kernel.org and verify its checksum against kernel.org's signed checksum list. The build command also checks the pinned archive digest before extracting or modifying anything:

```sh
mkdir -p work/downloads
curl --fail --location --output work/downloads/linux-6.18.66.tar.xz \
  https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.18.66.tar.xz
python3 scripts/build/build-kernel.py \
  --source-archive work/downloads/linux-6.18.66.tar.xz \
  --model k2-plus --output work/kernel-build --jobs 4
```

For Pro, select `--model k2-pro`. To reuse a build directory created by this script, add `--reuse`. An unrelated nonempty directory is rejected. The integration script refuses an unrecognized `drivers/k2` directory and unexpected upstream integration points. It changes only the extracted source/build workspace.

The script extracts the pinned source, stages the board drivers, adds their Kconfig/Makefile hooks, adds the Plus/Pro ARM machine matches and prevents generic CPU frequency initialization from running before K2 profile selection. It then builds the kernel and compiles the selected device tree.

Artifacts are written under `work/kernel-build/artifacts/<model>/`:

| File | Purpose |
| --- | --- |
| `zImage` | ARM compressed kernel |
| `<model>.dtb` | Explicit model's device tree |
| `zImage-dtb` | Kernel with that single DTB appended |
| `kernel.config` | Resolved build configuration |
| `manifest.json` | Model, source digest, compiler version, source-input hashes and artifact hashes |
| `modules.tar` | Normal-profile modules and depmod metadata under the exact kernel release directory |

These files are **not an installable Creality update**. Android boot-image wrapping, bootloader handoff, model checks, partition layout, signing and distribution OTA assembly need separate integration and validation. The script performs no installation or printer I/O.

## Board behavior

- The PWM driver uses the named module and bus clocks. It preserves pair clock selection and unrelated channels, changes only a requested channel's enable/gate bits and never resets the controller to disable a channel. It rejects unsupported clock sources and changes to the timing or polarity of an already running channel. Channels 5 and 7 serve the backlight and CPU regulator in the board descriptions.
- CPU frequency initialization reads the speed and bin NVMEM cells without writing them. The speed cell spans 16 bytes; selection uses its first little-endian word. Speed `0x6000` selects profile 0; otherwise bin bits `0xe000` select profile 2, or profile 1 when clear. Voltages and supported frequencies come from the selected tree. Read errors defer or stop initialization rather than inventing a profile.
- The Plus panel uses RGB output with GPIO serial initialization. The Pro panel uses two-lane MIPI DSI. Both use their own timing, supply and reset definitions.

The baseline retains broad reference-kernel options to reduce unrelated changes. Driver trimming and performance tuning require measured validation rather than assuming a smaller configuration will be faster.

## Firmware and root filesystem contract

Load firmware from the K2 Unlocked root filesystem. The standard and minimal SSH
profiles package the Broadcom wireless stack as modules, so firmware and board
settings can be prepared before radio probing. Install the matching `modules.tar`
and preserve its release directory and depmod metadata. Module artifacts from a
different kernel build are not interchangeable.

The standard profile supports Zstandard-compressed firmware, as used by Alpine's
firmware packages. The composed root filesystem must supply compatible Broadcom
firmware, K2-specific NVRAM and regulatory data for BCM43456 variants. A matching
chip number does not establish that another board's NVRAM is safe to use. Retain
firmware license notices and provenance; keep per-printer MAC addresses,
credentials and account data out of generic images. Runtime identity must come
from the individual printer's preserved storage. See the
[network integration contract](platform-networking.md).

The normal Alpine profile uses its packaged mdev OpenRC service. The standard
kernel enables `CONFIG_UEVENT_HELPER` with an empty initial helper path so that
service can register `/sbin/mdev` for hotplug events. Do not assume devtmpfs alone
provides mdev's device permissions or firmware/event handling. The restricted
kernel-test userspace retains its separate startup contract.

The reference configuration also enabled an out-of-tree AIC8800 stack that upstream Linux does not provide. This integration does not include that stack or its firmware. An AIC-equipped board therefore requires a separate driver/firmware work item before networking can be considered supported. Do not assume a Broadcom result covers every hardware revision.

## Validation and recovery

Run the host regression suite:

```sh
python3 -m unittest discover -s tests -v
```

Before a hardware trial, review the complete enabled-device bindings, voltage/frequency tables, pin ownership, thermal behavior, storage geometry and boot-image format against the target board. Qualify a bounded log-retrieval path and a recovery method for that exact board. The user-facing kernel-test workflow does not require a USB or serial cable. CPU regulator PWM and display initialization require electrical and runtime checks; compilation and reference binary behavior cannot replace them.

A hardware trial must keep a known working boot path and preserve bootloader/environment, partition metadata, factory identity, calibration, user data and account-related state. Do not package reference NVMEM values, MAC addresses, serial numbers, tokens or account files. This build neither reads nor replaces those printer files. Preserving them during installation is a separate installer obligation.

Creality documents [K2 Plus mainboard USB flashing](https://wiki.creality.com/en/k2-flagship-series/k2-plus/firmware-flashing). The procedure needs a suitable vendor programming image and USB access; its erase options can affect user data. Offline checks cannot establish USB recovery or guarantee restoration of identity or calibration. Restoring a stock root filesystem alone does not verify complete rollback.

## D1 Ethernet reference clock

The board integration applies a two-patch series from `kernel/patches/`. The D1 MAC can optionally consume its existing `ephy` clock before MAC/MDIO probe. Device-managed clock acquisition releases it on probe failure or unbind. The change does not set clock rates or change the CPU, regulator or actuator configuration. Other MAC variants retain their clock limits.

The staging script checks the entire series before writing and rejects changed contexts or a partially applied series. Build manifests include the patch hashes. Kernel compilation and patch style checks complement the source-integration tests.

For binding checks, install `dtschema` in a local development environment, then run these commands against the staged source:

```sh
dt-doc-validate "$LINUX_SOURCE/Documentation/devicetree/bindings/net/allwinner,sun8i-a83t-emac.yaml"
dt-mk-schema -j -u -o work/emac-binding.json \
  "$LINUX_SOURCE/Documentation/devicetree/bindings/net/allwinner,sun8i-a83t-emac.yaml"
python3 tools/kernel-test/host/check-emac-binding.py --schema work/emac-binding.json
```

The clock-contract check covers optional and enabled D1 reference clocks, rejects mismatched names, and preserves A64 and A523 behavior. It consumes the processed schema so inferred tuple lengths are checked.

Full validation of the Ethernet node also exposes legacy `allwinner,sid-chipid` cell naming and an external-PHY LED property that upstream bindings reject. Those properties are unchanged by this clock patch. Validate those properties separately; the clock-contract check cannot establish that the complete node or board meets upstream schemas.
