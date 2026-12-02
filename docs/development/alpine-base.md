# Build the Alpine base filesystem

Use this guide to build the reusable ARMv7 Platform root filesystem on your
development host. The archive supplies the dependencies that firmware
assembly pairs with the application artifacts.

## Before you begin

Install Python 3.12 or later, PRoot, a static `qemu-arm`, and an ARM musl
cross-compiler. PRoot requires permission to trace local processes. Use
the package cache and resolved wheelhouse that match the checked-in locks.
See the [Python runtime reference](python-runtime.md).

## Build

1. From the repository root, run the Alpine builder.

   ```sh
   python3 platform/build/build-alpine.py \
     --cache APK_CACHE --output BUILD_DIR \
     --proot PROOT --qemu QEMU_ARM --cc ARM_MUSL_CC \
     --wheelhouse WHEELHOUSE
   ```

   Replace each uppercase value with a local path. Choose a fresh
   `BUILD_DIR`. To fill a missing APK cache from the pinned sources, add
   `--fetch`. To bootstrap the wheel builder, omit `--wheelhouse`.

2. Check `BUILD_DIR/artifacts/` for `rootfs.tar` and `manifest.json`.
   Confirm that the archive matches the manifest digest and includes the
   expected package and virtual-environment records.

The builder checks the installed runtime in ARM emulation, including Python
imports and native libraries, the camera codec, nginx, and `taskset`.
See [release preparation](platform-versioning.md) for the versioned build.
