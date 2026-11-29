# Diagnostic B-tail snapshots

The optional B-tail logger retains an early startup snapshot when USB reporting is unavailable. It uses a marked, otherwise unused window in kernel slot B. It does not mount shared storage or write kernel A, rootfs partitions, the environment, identity or calibration data.

This path still requires Linux, internal MMC and diagnostic init to start. An empty record cannot identify an earlier failure. The snapshot contains kernel identity, early init output, the USB setup result and kernel messages; it precedes shared-storage preparation and does not prove that later startup completed.

## Format and write limits

The supported printer layout has a 16 MiB `bootB` partition at `mmcblk0p5`. The final 2 MiB form the log window:

| Range within B | Purpose |
| --- | --- |
| 0–14 MiB | Existing boot image; never written by the logger |
| 14 MiB–14 MiB + 4 KiB | Immutable marker and geometry checks |
| Next 4 KiB | Record header, committed last |
| Remaining window | One bounded snapshot |

Preparation refuses a boot payload that overlaps this window or a window containing any nonzero byte. The writer requires `k2_slot_log=1` in the boot command line, an internal MMC target, partition number/name/size checks, matching block-device numbers, an exclusive lock, a valid marker and an unchanged image-prefix CRC. It never clears a block read-only flag. A used or partially written record cannot be overwritten.

The payload is flushed before its commit header. Recovery rejects incomplete headers, invalid lengths, checksum failures and unexpected trailing data. CRC-32 detects corrupt or incomplete records; trial provenance comes from the manifest's SHA-256, verified backups and full staged-image read-back.

The writer also supports `vda5` on the explicit `linux,dummy-virt` ARM test platform. Its `--fixture` mode accepts only an owned, private, single-link regular file of the exact slot size. Neither interface accepts an arbitrary block-device path.

The kernel builder and image assembler require `FILE_LOCKING` in the resolved diagnostic configuration so the exclusive-writer check is available.

## Use and validation

Prepare and inspect regular-file images with the [slot-log development guide](../development/slot-log-validation.md). Live logging requires the same-printer stock control, verified inactive-slot backup and qualified one-time route. Keep normal selectors unchanged and recover records through `kernel-test` before restoring the original payload.

Snapshots can contain printer identifiers and private kernel output. Keep raw snapshots outside Git and release payloads. Publish sanitized findings in the relevant PR or release record.
