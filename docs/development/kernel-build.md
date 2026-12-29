# Build the K2 kernel

Use this guide to build a shared K2 Plus, K2 Pro and K2 boot image and its modules
on a Linux development host. See the [kernel reference](../kernel/README.md)
for board selection and the boot format.

## Before you begin

On Ubuntu, install the kernel and audit prerequisites.

```sh
sudo apt-get update
sudo apt-get install -y build-essential patch python3 python3-venv \
  gcc-arm-linux-gnueabihf binutils-arm-linux-gnueabihf \
  flex bison bc libssl-dev libelf-dev kmod
python3 --version
arm-linux-gnueabihf-gcc -dumpmachine
python3 -m venv work/kernel-audit
work/kernel-audit/bin/python -m pip install unicorn==2.1.4
```

Use Python 3.12 or newer. The ARM compiler should report
`arm-linux-gnueabihf`. The builder verifies the pinned Linux archive
before extraction. The builder applies the patch set under
`kernel/patches/6.18.66/` for this Linux source version.

## Build

1. Set `K2_KERNEL_VERSION` to the selected build version for local builds. CI calculates it independently from Platform.
2. Build the shared image from the repository root.

   ```sh
   python3 kernel/build/build-kernel.py --shared --fetch --output work/kernel --jobs 4
   ```

   The default cache is `work/cache/`. For an offline build, omit
   `--fetch` and use the cached archive, or pass a verified local path
   with `--source-archive`. Use `--reuse` only with this builder's
   existing output directory. For a signed firmware candidate, see
   [signed maintenance update handoff](../architecture/firmware-assembly.md#separate-signed-maintenance-updates)
   before building the final kernel.

3. In `kernel/artifacts/<kernel-release>/`, confirm that the versioned boot image,
   `modules.tar`, `kernel.config`, and `manifest.json` are present. A rebuild
   replaces that release's directory after compilation. `--output` holds
   the source and build workspace.

## Kernel build checklist

- Build one shared image with all three device trees embedded.
  The release folder contains the image, `kernel.config`, `modules.tar`,
  and `manifest.json`. The manifest records the image and module archive
  checksums. The matching compressed ELF is at
  `<output>/build/arch/arm/boot/compressed/vmlinux`. Use the same image
  SHA-256 for compatibility testing and firmware assembly.
- Read the selected compression and `CONFIG_INITRAMFS_SOURCE` in
  `manifest.json` under `boot_config`. Before rebuilding the same version
  for comparison, save the existing release folder and its matching ELF
  outside the build and artifact directories. A different `--output`
  separates the compile workspace. A same-version build replaces its
  artifact folder.
- Review `CONFIG_ARM_APPENDED_DTB`, `CONFIG_ARM_ATAG_DTB_COMPAT`,
  and the command-line configuration. Keep `CONFIG_CMDLINE_FORCE` disabled in
  the shared build so U-Boot can supply the target root and init settings for
  each boot path.
- Check that GPT, Sunxi MMC, devtmpfs, and SquashFS with gzip support are
  built in. The compatibility filesystem must mount before userspace can
  load modules. Verify `CONFIG_BLK_DEV_WRITE_MOUNTED=y` for the bounded evidence
  writer, which writes outside the mounted SquashFS.
- The shared Android image command line appends `init=/sbin/init` to the
  bootloader's arguments. Keep this image-specific entry so direct-root
  boot-once and permanent startup use the same init program. The stock MMC
  template supplies the selected root device and leaves filesystem detection
  to Linux. The
  [EHCI interrupt-coalescing default](../kernel/README.md#usb-interrupt-coalescing)
  is applied by a driver source patch, independently of the image command line.
- For a build with a maintenance initramfs, verify that its `/init` recognizes
  the compatibility flags, mounts the test root read-only, and hands off to
  `/sbin/init`. Without that initramfs, Linux mounts the test root directly.
- Run the selector audit below against the exact image and matching ELF.
  Verify the real U-Boot handoff and startup on hardware before qualifying
  the image. An offline selector pass covers tree selection and argument
  preservation under the modeled inputs.

## Verify the build

Run the artifact audit against the image and ELF from the same build. It
checks the resolved kernel config, build manifest, and all three compiled device
trees. It then emulates the ARM selector code for valid, conflicting, and
malformed inputs. This audit requires no VM boot.

```sh
release=$(cat work/kernel/build/include/config/kernel.release)
image="kernel/artifacts/$release/$release.img"
work/kernel-audit/bin/python kernel/tests/audit-shared-boot.py \
  --image "$image" \
  --compressed-elf work/kernel/build/arch/arm/boot/compressed/vmlinux
```

The audit checks these properties of the build.

- **Resolved config.** Appended DTB support, ATAG-to-DTB handoff, and
  bootloader command-line handling are built in. Forced kernel arguments
  are disabled. GPT, MMC and MMC block, Sunxi MMC, devtmpfs and its
  automount, SquashFS with gzip and Zstd, loop devices, OverlayFS, and
  writes outside a mounted block filesystem for the bounded evidence writer
  are built in. Kexec, its core support, ARM CPU hotplug and automatic kernel
  load-address calculation are also required. IPv6 and SYN-cookie support
  are required in the standard configuration.
- **Compiled trees.** All three board identities, the eMMC controller and its
  supplies, the Goodix I²C address and interrupt/reset wiring, and each
  board's panel and regulator references match the expected layout.
- **ARM selector.** An explicit K2 identity or the exact argument
  `k2_compat_model=k2` selects the base K2 tree. Otherwise, a Pro identity
  or a DSI panel selects Pro. Plus remains the default. A truncated embedded
  tree leaves the appended tree intact. Valid handoffs preserve boot arguments.
- **Firmware memory.** All three compiled trees reserve the stock secure-firmware
  region. The ARM selector preserves incoming firmware and display reservations,
  and a repeated handoff leaves the reservation table unchanged.
- **Artifact identity.** The compressed ELF matches the image. The
  manifest's boot settings and digests agree with the config, image,
  compressed kernel, and embedded trees.

The [maintenance init host test](../../platform/tests/test_maintenance_bootstrap.py)
runs the compatibility boot-argument parser and init script with stubbed
mount and `switch_root` commands. It verifies the read-only SquashFS mount
request and the handoff to `/sbin/init`. Follow the
[signed maintenance update handoff](../architecture/firmware-assembly.md#separate-signed-maintenance-updates)
to verify the module archive and the kernel digest used in assembly.

Apply [hardware acceptance criteria](kernel-validation.md)
before qualifying the build on a printer. Use
[Known boot warnings and rationale](../kernel/boot-warnings.md) to distinguish
accepted fallback messages from initialization failures. A successful build or
selector audit does not qualify hardware, permanent boot, or kexec handoff.

## Change the upstream Linux version

An upstream version change affects the source archive, patch contexts, board
integration, configuration, and artifact validation. Keep the existing build
and module artifacts available for rollback while preparing the new version.

1. Update `VERSION` and `ARCHIVE_SHA256` in the
   [kernel builder](../../kernel/build/build-kernel.py), and `LINUX_VERSION` in
   the [support script](../../kernel/build/apply-kernel-support.py). Use a new
   output directory; `--reuse` is for the same pinned source archive.
2. Rebase the patch set into `kernel/patches/<linux-version>/`. Review upstream
   changes to the driver interfaces used by `kernel/drivers/`, along with the
   ARM decompressor, libfdt, clocks, regulators, and device-tree bindings.
   Update the support script's source checks for the new upstream contexts.
3. Preserve the [firmware-memory contract](../kernel/README.md#firmware-owned-memory)
   when adapting board selection. Both compiled trees need the fixed
   reservation; the selector must retain incoming reservations and boot inputs.
4. Review version-specific guards in module packaging, image validators, and
   test fixtures. Keep deliberate support for older formats covered by tests.
   Resolve configuration changes with `olddefconfig`, then compare the result
   with the required built-ins and boot settings in the build checklist above.
5. Build and package a matching kernel and module archive. Modules from another
   Linux release are not a substitute, even when the board configuration is
   unchanged. Verify their digests and `/lib/modules/KERNEL_RELEASE/` metadata.
6. Run the host suite and shared-image audit, then follow
   [hardware validation](kernel-validation.md) for each boot route and model.
   Qualify normal startup before a kexec trial. Preserve the saved recovery
   target throughout those trials.

For build failures, inspect the builder's source-version check, patch dry-run
errors, resolved `kernel.config`, and artifact manifest first. For a build that
passes offline checks but fails on the printer, use the
[reservation troubleshooting procedure](../kernel/README.md#troubleshoot-missing-or-conflicting-reservations)
and the [boot lifecycle reference](../architecture/boot-lifecycle.md) to separate
image selection, early kernel startup, root mounting, and service startup.

## Kernel source map

| Change | Source |
| --- | --- |
| Shared kernel options | [k2_defconfig](../../kernel/configs/k2_defconfig) supplies the starting config for the standard shared image. |
| Board wiring | [K2 Plus DTS](../../kernel/dts/k2-plus.dts) and [K2 Pro DTS](../../kernel/dts/k2-pro.dts) describe each board. |
| Early board selection | [ARM selector](../../kernel/boot/k2-device-tree.h) chooses the embedded tree from the bootloader handoff. |
| K2 driver code | [Kernel drivers](../../kernel/drivers/) contains board-specific driver source. |
| Changes to upstream Linux | [Linux 6.18.66 patches](../../kernel/patches/6.18.66/) contains the patches applied by the [support script](../../kernel/build/apply-kernel-support.py). |
| Developer diagnostics | [diagnostic_defconfig](../../kernel/configs/diagnostic_defconfig) supplies the base for `diagnostic` and `minimal-ssh`. The [minimal Linux fragment](../../kernel/configs/minimal_linux.fragment) adds the options specific to `minimal-ssh`. The compatibility bundle uses the standard shared kernel. |

## Scribbler boot and camera checks

Open [Test kernel boot compatibility (ARM emulation)](https://github.com/carmanspb/k2-unlocked-platform/actions/workflows/kernel-audit.yml)
to see the results or run it manually. The workflow also runs on pull requests to
`develop` and `main` and on pushes to `develop` that change kernel inputs,
device trees, the ARM boot audit or the Scribbler workflow and probes.
Installer, hardware report and Python unit test changes use the regular
Platform verification suite. Firmware assembly runs separately.

The kernel and emulator build in parallel. The probe cache tracks the pinned
Scribbler revision and build inputs. Up to four runners check peripherals,
boot, chamber streaming and secondary USB streaming using the same kernel. Each runner tests two configurations
at a time. The combined report checks both image hashes and shows clean first
attempts for each model. Download `kernel-validation` for the combined Markdown
report or
`scribbler-kernel-report` for the image SHA-256, per-panel JSON results and
serial logs. A nonempty flagged sequence-zero startup buffer is reported in
yellow only if the same open stream produces 60 subsequent clean consecutive
frames. A later error, missing sequence, short capture or incorrect interrupt
batching fails the job. The test does not reopen the stream.

The [Scribbler probe](https://github.com/carmanspb/scribbler/tree/369d62f9fa1cfbdffbf4da285e0b8d61672a5286/tools/k2-kernel)
injects five K2 Plus and two K2 Pro panel names. Each boot checks the selected
driver, framebuffer and touch input registration. Boots with USB devices also
check serial ports, both camera paths and Pro SDIO enumeration.

The base K2 capture runs supply `k2_compat_model=k2` for each DSI panel.
They require the exact machine name `Creality K2`, the selected panel,
the framebuffer, Goodix and both USB controllers. The emulator tests the
720p H.264 path. The factory camera model and mode still need confirmation.

Streaming tests attach the same synthetic H.264 camera to each USB
controller in turn. They check 60 frames per transfer mode and confirm the
kernel logs batching only on the chamber controller. The secondary controller
is a negative control. Isochronous streams use QEMU instruction-counted
time to keep USB scheduling independent of host load during frame encoding.
Every buffer, including the startup buffer, is checked and any fault is reported. These tests cannot verify the real nozzle camera's
MJPEG stream, display output, touch response, Wi-Fi association or physical
interrupt rates. See [hardware validation](kernel-validation.md) for printer tests.

### Peripheral matrix

The workflow builds the pinned fork's ARM emulator from source. Open
`hardware/hardware.md` in the artifact for the board, panel, radio and
simulated RS-485 versions in each case. Use `hardware/hardware.json` to
find the corresponding serial log. The probe checks UART transmission,
RS-485 version queries, SDIO identities, Ethernet registration, a read
from temporary eMMC and CDC ACM binding through the secondary USB hub.
An empty radio and RS-485 configuration checks for false detections.

The two base K2 fixtures exercise the Pro DSI tree with the K2 machine
options. Their Z switch descriptions differ outside the kernel. These
tests do not qualify an F021 boot target, motion or physical accessories.
