# Developer boot on a K2 Plus

The developer bootstrap stages one boot of a dependency-only firmware in
the inactive slot. It permanently replaces that slot's kernel and root
filesystem. The confirmed slot remains the default and retains its payloads.
The bootstrap leaves the factory partition table in place. It records the original boot
environment privately before changing the temporary one-time handler.

The bootstrap compares the persistent kernel and root selectors with the
running root, then derives the candidate from their result. A trial session
whose running root differs from the confirmed slot cannot stage an image.
The current physical qualification covers A confirmed and B candidate.
A reverse-direction write requires its own verified one-time boot and recovery route.

## Collect the stock inventory

With separate authorization for a read-only inspection, run
`python3 -B bootstrap.py --inventory` on idle confirmed stock firmware from a trusted copy of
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

- The K2 Plus standard kernel built with `--developer-slot B` for the current qualified route, including its
  manifest, configuration, DTB and matching modules. This option forces the selected
  candidate root and init arguments even if the bootloader supplies different arguments.
  Use the [kernel build command](kernel-build.md#build) with the extra option and a dedicated output directory.
- A 300 MiB ext4 image from the dependency-only base and the matching module
  archive. Build it with the developer storage hook and default password seed
  using the command below. The hook checks the reference UDISK geometry and
  creates the private layout on first boot and starts Wi-Fi with DHCP.
  Connection settings remain on the printer’s UDISK.
- A private, same-printer qualification directory containing
  `qualification.json`, `pair-route.json`, `pair-route-evidence.json` and
  `pair-recovery.json`. Recovery qualification must match the current factory
  geometry, boot environment and original payload hashes. Overwriting the inactive slot
  changes those hashes, so a later trial needs matching evidence again.

Build the developer root filesystem with e2fsprogs that supports tar input and
libfdt available on the build host.

```sh
platform/developer-boot/build-rootfs.sh "$BASE_ARTIFACTS" "$STANDARD_KERNEL_ARTIFACTS" "$DEVELOPER_ROOTFS_EXT4"
```

On a fresh install, sign in as `root` with password `k2unlocked`. Use an
isolated test network because this password is public. The developer image
carries the password hash. On first boot the hook seeds the persistent hash
only if it is absent. Dropbear generates its device-specific host key in
persistent storage.

On the build host, with e2fsprogs and libfdt available, assemble the private bundle:

```sh
python3 platform/developer-boot/prepare.py \
  --kernel "$STANDARD_KERNEL_ARTIFACTS" --rootfs "$DEVELOPER_ROOTFS_EXT4" \
  --qualification "$PRIVATE_QUALIFICATION" --output "$PRIVATE_DEVELOPER_BUNDLE"
```

The assembler disables the controller UARTs in the supplied DTB and checks
the init configuration and enabled OpenRC services. It checks that the
application directories are empty. It uses the reviewed one-time boot
mechanism, separate from the compatibility tool's commands and state.

## Run an authorized trial

After explicit physical-trial authorization, put the reviewed bundle under
`/mnt/UDISK/.k2-unlocked/developer-boot/` on confirmed stock firmware. The bundle directory must
be root-owned with mode `0700`, as must its `.k2-unlocked` and `developer-boot` parents.
Keep the two payload files root-owned with mode
`0600`. Finish any print, leave the machine idle and keep it idle through staging. Run one firmware operation at a time.

Keep the printer associated with its Wi-Fi network on stock firmware. Use
`python3 platform/developer-boot/prepare-wifi.py --radio-only` with the approved
private profile as input to prepare the radio firmware, calibration and country
files. Stage that directory as `/mnt/UDISK/.k2-unlocked/wifi-radio` on the same
printer with mode `0700` and root-owned mode-`0600` files. This export excludes the
Wi-Fi credential. The bootstrap selects the active network from stock firmware
and privately provisions its WPA-PSK settings before writing the inactive slot.
Unsupported or ambiguous settings stop the bootstrap before staging.

From the bundle directory on confirmed stock firmware, run the read-only check first:

```sh
python3 -B bootstrap.py --check "$REVIEWED_DEVELOPER_IMAGE_MANIFEST_SHA256" \
  --wifi-radio /mnt/UDISK/.k2-unlocked/wifi-radio
```

It checks the candidate, the observed stock state and the recovery evidence.
An authorized destructive run repeats those checks immediately before staging:

```sh
python3 bootstrap.py --overwrite-inactive "$REVIEWED_DEVELOPER_IMAGE_MANIFEST_SHA256" \
  --wifi-radio /mnt/UDISK/.k2-unlocked/wifi-radio
```

This writes both inactive payloads without a backup. The bootstrap verifies readback
and the confirmed-slot payloads before arming the one-time request. Reboot only
after it confirms that the candidate is armed:

```sh
/sbin/reboot
```

The developer system remains up for SSH inspection until you reboot it. The
bootstrap adds no countdown, touchscreen sequence, or automatic return.
Collect read-only evidence with the separate
[collector](../../platform/developer-boot/collect-evidence.py) if needed. Keep
its output private. Regulator and clock data are software readbacks.

Follow the [return procedure](../recovery/developer-boot.md) to finish.
