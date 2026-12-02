# Build the Alpine base filesystem

Build the ARMv7 base archive on a Linux development host. The final export
contains prebuilt dependency environments for Klipper and Moonraker.
Firmware assembly supplies the application files.

## Before you begin

On Ubuntu, install the host utilities.

```sh
sudo apt-get update
sudo apt-get install -y python3 proot qemu-user-static curl xz-utils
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
  --proot "$PROOT" --qemu "$QEMU_ARM" --cc "$ARM_MUSL_CC"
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

## Export the base archive

```sh
python3 platform/build/build-alpine.py \
  --cache work/cache/alpine --output work/alpine \
  --proot "$PROOT" --qemu "$QEMU_ARM" --cc "$ARM_MUSL_CC" \
  --wheelhouse work/component-wheels/wheels
```

Check `work/alpine/artifacts/rootfs.tar` against `manifest.json` in the
same directory. The builder checks package versions, Python imports and
native libraries, the camera codec, nginx, and `taskset` in ARM emulation.
For a versioned export from a clean checkout, see the
[release guide](platform-versioning.md).
