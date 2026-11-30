# Developer boot on an A-default K2 Plus

The developer bootstrap stages one boot of a dependency-only firmware in
Slot B. It permanently replaces the existing B kernel and root filesystem.
Slot A remains the default. The bootstrap leaves the factory partition table
and the A kernel and root filesystem in place. It records the original boot
environment privately before changing the temporary one-time handler.

## Collect the stock inventory

With separate authorization for a read-only inspection, run
`python3 -B bootstrap.py --inventory` on idle stock A from a trusted copy of
the bootstrap and its shared Python helpers. This works without a candidate
image or private qualification files. It prints the current root, partition
map, UDISK partition, and firmware and boot-environment hashes. Capture stdout
on the build host in a private file. It contains the printer serial number.
The inventory reads both slot pairs and can take time.

Use the observation to match the actual printer to existing recovery evidence
and to select the UDISK input for a reviewed activation hook. The observation
does not establish that the one-time boot or physical return route works.

## Prepare offline

Use these inputs:

- The K2 Plus standard kernel built with `--developer-slot-b`, including its
  manifest, configuration, DTB and matching modules. This option forces the B
  root and init arguments even if the bootloader supplies different arguments.
  Use the [kernel build command](kernel-build.md#build) with the extra option and a dedicated output directory.
- A clean 300 MiB ext4 image made from the dependency-only base. It needs the
  matching kernel modules and a reviewed developer storage activation hook.
  The hook must verify the existing UDISK, use the private K2 Unlocked tree
  and provision Dropbear according to the [storage contract](../architecture/platform-storage.md).
  Review the hook and image for application content, unexpected startup
  commands and credentials. Keep actual settings and keys on the selected
  persistent storage.
- A private, same-printer qualification directory containing
  `qualification.json`, `pair-route.json`, `pair-route-evidence.json` and
  `pair-recovery.json`. Recovery qualification must match the current factory
  geometry, boot environment and original payload hashes. Overwriting B
  changes those hashes, so a later trial needs matching evidence again.

On the build host, with e2fsprogs and libfdt available, assemble the private bundle:

```sh
python3 tools/developer-boot/prepare.py \
  --kernel "$STANDARD_KERNEL_ARTIFACTS" --rootfs "$DEVELOPER_ROOTFS_EXT4" \
  --qualification "$PRIVATE_QUALIFICATION" --output "$PRIVATE_DEVELOPER_BUNDLE"
```

The assembler disables the controller UARTs in the supplied DTB and checks
the init configuration and enabled OpenRC services. It checks that the
application directories are empty. It uses the reviewed one-time boot
mechanism, separate from the compatibility tool's commands and state.

## Run an authorized trial

After explicit physical-trial authorization, put the reviewed bundle under
`/mnt/UDISK/.k2-unlocked/developer-boot/` on stock A. The bundle directory must
be root-owned with mode `0700`, as must its `.k2-unlocked` and `developer-boot` parents.
Keep the two payload files root-owned with mode
`0600`. Finish any print, leave the machine idle and keep it idle through staging. Run one firmware operation at a time.

From that bundle directory on stock A, run the read-only check first:

```sh
python3 -B bootstrap.py --check "$REVIEWED_DEVELOPER_IMAGE_MANIFEST_SHA256"
```

It checks the candidate, the observed stock state and the recovery evidence.
An authorized destructive run repeats those checks immediately before staging:

```sh
python3 bootstrap.py --overwrite-slot-b "$REVIEWED_DEVELOPER_IMAGE_MANIFEST_SHA256"
```

This writes both B payloads without a backup. The bootstrap verifies readback
and the original A payloads before arming the one-time request. Reboot only
after it confirms that B is armed:

```sh
/sbin/reboot
```

The developer system remains up for SSH inspection until you reboot it. The
bootstrap adds no countdown, touchscreen sequence, or automatic return.
Collect read-only evidence with the separate
[collector](../../tools/developer-boot/collect-evidence.py) if needed. Keep
its output private. Regulator and clock data are software readbacks.

Follow the [return-to-A procedure](../recovery/developer-boot.md) to finish.
