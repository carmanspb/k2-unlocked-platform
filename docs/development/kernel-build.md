# Build the K2 kernel

Use this guide to build a shared K2 Plus and K2 Pro boot image and its modules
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
before extraction.

## Build

1. Use the checked-in `kernel/VERSION` for a first build. Change it when
   preparing a new kernel version. Platform userspace has its own
   `platform/VERSION`.
2. Build the shared image from the repository root.

   ```sh
   python3 kernel/build/build-kernel.py --shared --fetch --output work/kernel --jobs 4
   ```

   The default cache is `work/cache/`. For an offline build, omit
   `--fetch` and use the cached archive, or pass a verified local path
   with `--source-archive`. Use `--reuse` only with this builder's
   existing output directory. For a signed firmware candidate, see
   [installer handoff](../architecture/firmware-assembly.md#installer-handoff)
   before building the final kernel.

3. In `work/kernel/artifacts/shared/`, confirm that the versioned boot image,
   `modules.tar`, `kernel.config`, and `manifest.json` are present.

## Verify the build

Run the compiled selector audit against the image and ELF from the same build.

```sh
image=$(find work/kernel/artifacts/shared -maxdepth 1 -name '*.img')
work/kernel-audit/bin/python kernel/tests/audit-shared-boot.py \
  --image "$image" \
  --compressed-elf work/kernel/build/arch/arm/boot/compressed/vmlinux
```

The audit exercises both board routes in an emulator. Confirm that they
select the expected trees and retain boot arguments. Compare the image
digest with the inputs used by the compatibility bundle and firmware assembly.

Apply [hardware acceptance criteria](kernel-validation.md)
before qualifying the build on a printer.
