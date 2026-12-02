# Build the K2 kernel

Use this guide to build a shared K2 Plus and K2 Pro boot image and its modules
on a Linux development host. See the [kernel reference](../kernel/README.md)
for board selection and the boot format.

## Before you begin

Install Python 3.12 or later, GNU make and patch, the ARM hard-float cross-toolchain,
binutils, a host C compiler, flex, bison, bc, OpenSSL and libelf development
headers, and kmod. Obtain the Linux source archive pinned in the
[kernel builder](../../kernel/build/build-kernel.py). Use a fresh output
directory or a build cache created by that builder.

## Build

1. Set the K2 kernel version in `kernel/VERSION`. Keep the Platform userspace
   version in `platform/VERSION` independently.
2. Build the shared image from the repository root.

   ```sh
   python3 kernel/build/build-kernel.py --shared \
     --source-archive LINUX_ARCHIVE --output BUILD_DIR --jobs 4
   ```

   Replace `LINUX_ARCHIVE` with the pinned archive and `BUILD_DIR` with your
   build directory. Add `--reuse` only to reuse a cache created by this
   builder. To build a signed-firmware candidate, supply its reviewed archive
   with `--maintenance-initramfs MAINTENANCE_ARCHIVE` before assembling the firmware.

3. In `BUILD_DIR/artifacts/shared/`, confirm that the versioned boot image,
   `modules.tar`, `kernel.config`, and `manifest.json` are present.

## Verify the build

Run the compiled selector audit with the Python Unicorn package and the ARM
cross-toolchain installed.

```sh
python3 kernel/tests/audit-shared-boot.py \
  --image BOOT_IMAGE --compressed-elf COMPRESSED_ELF
```

Replace `BOOT_IMAGE` with the shared image and `COMPRESSED_ELF` with
`BUILD_DIR/build/arch/arm/boot/compressed/vmlinux`. Confirm that both model
routes select the expected tree and retain the boot arguments. Compare the
image digest with the inputs used by the compatibility bundle and firmware
assembly.

Apply [hardware acceptance criteria](kernel-validation.md#acceptance-criteria)
before qualifying the build on a printer.
