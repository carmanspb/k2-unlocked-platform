# Platform userspace profiles

- `profiles/system/` owns the Alpine package lock and native storage checker for
  the normal base system. Build it with `platform/build/build-alpine.py`; see the
  [Alpine build guide](../../docs/development/alpine-base.md).
- `profiles/kernel-test/` owns the restricted Buildroot defconfig, BusyBox fragment
  and diagnostic overlay. Build it with `platform/build/build-rootfs.py`; see the
  [diagnostic userspace guide](../../docs/development/minimal-linux.md).
- `configs/` and `hooks/` configure the restricted Buildroot packages only.
- `Config.in`, `external.desc` and `external.mk` define its Buildroot external tree.

Both produce credential-free userspace artifacts, not complete installation
packages. Normal OpenRC service sources live in `services/`. Application
selection, configuration and full firmware assembly belong to main K2 Unlocked.
