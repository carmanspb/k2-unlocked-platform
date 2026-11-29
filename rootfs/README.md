# Base Linux userspace

- `profiles/kernel-test/` owns the restricted diagnostic defconfig, BusyBox
  fragment and overlay. Overlay paths are relative to the target `/`.
- `profiles/system/` owns the independent base-system defconfig, BusyBox fragment
  and normal startup overlay. See the [base-system guide](../docs/development/base-system.md).
- `configs/` holds shared package configuration, including Dropbear options.
- `hooks/` contains build-host finalization and package configuration hooks.
- `Config.in`, `external.desc` and `external.mk` define the Buildroot external tree.

The builder is [`scripts/build/build-rootfs.py`](../scripts/build/build-rootfs.py).
Read the [userspace guide](../docs/development/minimal-linux.md) for build inputs,
private provisioning and qualification boundaries. Application release assembly
belongs to the main K2 Unlocked distribution, not this overlay.
