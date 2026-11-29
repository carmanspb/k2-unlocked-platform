# Base Linux userspace

- `configs/` selects the pinned Buildroot profile and runtime dependencies.
- `overlay/` mirrors the paths installed on the printer.
- `hooks/` contains build-host finalization and package configuration hooks.
- `Config.in`, `external.desc` and `external.mk` define the Buildroot external tree.
- `busybox.fragment` enables the reviewed storage and startup utilities.

The builder is [`scripts/build/build-rootfs.py`](../scripts/build/build-rootfs.py).
Read the [userspace guide](../docs/development/minimal-linux.md) for build inputs,
private provisioning and qualification boundaries. Application release assembly
belongs to the main K2 Unlocked distribution, not this overlay.
