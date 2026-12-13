# Installed K2 Unlocked update architecture

**Status: proposed design.** This document covers update execution on an already installed K2 Unlocked system. First installation and the updater coordinator (discovery, notification, approval, scheduling, and UI) are outside this scope. No live-printer behavior is claimed here.

## Purpose

Existing users should receive compatible application and service changes through signed APK updates without rewriting firmware. Every K2 Unlocked distribution release also includes a complete installable package containing the approved component set for new users. A distribution release can therefore consolidate earlier APK updates without requiring an existing user to reinstall the distribution image.

A separate platform update replaces the K2 Unlocked kernel and/or base filesystem when APKs alone cannot deliver a change. A Platform release is not automatically a reason to run that path: the signed release metadata and installed compatibility contract determine what is required.

| Path | Payload | Partition writes |
| --- | --- | --- |
| APK update | Approved component, service, and configuration packages compatible with the installed Platform | None |
| Platform update | Kernel, base rootfs, modules, or a changed Platform compatibility contract | Installed K2 Unlocked boot/rootfs pair only |

Creality's boot/rootfs pair, partition table, bootloader, factory identity, and stock data remain untouched. K2 Unlocked's 300 MiB rootfs partition contains an ext4 container with `base.squashfs` and `writable.ext4`; it cannot hold a second full rollback image. Backups and transaction state therefore live on UDISK. Printer settings, calibration, credentials, user files, and application state already live on UDISK and must be preserved.

## Release and channel contract

The selected distribution channel applies to Platform and APK releases. Stable APKs are published at `k2unlocked` and beta APKs at `dev.k2unlocked`. Keep signed feeds separate by Platform major and channel. Package Feed already records supported Platform bases, package inventory, dependencies, hashes, and signing identity. A device must not silently mix channels or install an APK from a feed incompatible with its installed Platform.

Signed distribution metadata must identify the exact selected kernel, rootfs, module archive, APK snapshot, model support, Platform compatibility generation, and artifact hashes. It must explicitly classify an installed-system transition as APK-compatible, requiring a platform update, or unsupported. This classification comes from changed payloads and compatibility requirements, not the distribution release number. An APK that requires a newer Platform is blocked until that platform update completes; the future coordinator will notify the user and require the full update.

## APK update mechanism

Use only the signed, approved APK repository for the installed Platform major and selected channel. Resolve the exact approved transaction; do not run a blanket Alpine upgrade. Before mutation, verify signatures, hashes, dependencies, Platform compatibility, free space, printer idle state, exclusive update ownership, and recoverable package and configuration state. Cache required APKs and recovery inputs. Apply packages and explicit settings migrations, restart affected running services or record a required reboot, then check package state and service health.

On failure, resume or restore the previous approved package combination and matching settings. If recovery cannot be verified, keep normal printer operation disabled and produce a recovery report. Coordinator policy and user-facing approval are specified separately.

## Platform update mechanism

The platform mechanism overwrites only the installed K2 Unlocked pair. Its UDISK journal records exact source and target identities, hashes, backup paths, boot selection, and each durable transition. Operations must be retryable or safely reconcilable after interruption.

### Preflight and kernel trial

1. Verify the signed payload, installed identity, model and board, partition mapping and sizes, channel, Platform compatibility, backup space on UDISK, and printer-safe state before partition writes.
2. When a candidate kernel changes, use kexec to boot a bounded diagnostic runtime for an **installed-system candidate-kernel check**. This is separate from the first-install Compatibility Check, while reusing its applicable checks and result meanings.
3. Check the exact candidate kernel and device tree, model, online CPUs, visible memory and reservations, bounded kernel logs, read-only UDISK access, networking and available device enumeration, display/input detection, and a reliable report and return route. Incorporate other applicable checks from the current Compatibility Check. Physical touchscreen taps are optional; their absence is recorded as unverified, not as failure.
4. A failed or inconclusive required check stops the transaction before partition writes. Kexec does not prove bootloader startup or the new installed rootfs. A rootfs-only update with the exact installed kernel need not run a redundant candidate-kernel trial, but still needs the installed-image trial below.

### Backup, write, activation, and confirmation

1. Back up and verify the existing K2 Unlocked boot and rootfs payloads on restricted UDISK storage. This also retains the old writable overlay. Make the journal durable before proceeding.
2. Set the **saved default to the verified Creality pair** and read back both selectors. Do not write either K2 Unlocked partition unless this succeeds.
3. Enter the qualified RAM maintenance runtime. Write only the journaled K2 Unlocked boot/rootfs targets. Read back and hash the complete written payloads. Keep Creality selected.
4. Request a one-time boot into the candidate K2 Unlocked pair, without changing the saved default. Check the normal bootloader path, kernel/module identity, rootfs bootstrap, UDISK mounts, settings, networking, required services, and printer-control readiness. The kexec trial does not substitute for this confirmation.
5. Only after candidate health passes, set and verify K2 Unlocked as the saved default. Record confirmation durably. Remove UDISK payload backups after successful confirmation and recovery bookkeeping; retain a bounded result report.

If interrupted before confirmation, the next normal boot selects Creality. The backup and journal remain on UDISK so the prior matching K2 Unlocked pair can be restored from Creality or another independently bootable environment. A recovery implementation must validate the journal, partition targets, backup hashes, restored bytes, and boot selection. Whether an owner runs a command or accepts a recovery helper remains an open implementation decision. Keeping backup bytes without a qualified restoration route is insufficient.

### Writable overlay and additional apps

A full image supplies a coherent base and approved APK set. Do not copy the old writable overlay wholesale onto a new base: old files could shadow updated libraries, services, and APK metadata. Before replacement, inventory additional user-installed APKs with versions, origins, and dependencies. After core platform health passes, reinstall those that are compatible and available from verified packages. Report apps that cannot be restored; that failure does **not** roll back an otherwise healthy platform update. Retain the previous overlay in the UDISK backup until confirmation. Arbitrary rootfs edits outside APK ownership require explicit migration rules before preservation can be promised. All other user state remains on UDISK.

## Implementation ownership

| Repository | Responsibility |
| --- | --- |
| K2 Unlocked | Approve release combinations, publish complete installable images and signed update metadata, and reconcile older inactive-slot update documentation with this design. |
| Package Feed | Publish signed APK snapshots per Platform major and channel, with exact compatibility and package provenance. |
| Platform | Implement candidate-kernel kexec checks, UDISK journal and backup, Creality-default guard, RAM maintenance writes, one-time candidate boot, confirmation, and restore primitives. |
| Platform Services | Supply startup health and settings integration needed by both paths. |
| Future coordinator | Discover and classify available updates; notify, obtain approval or apply policy, trigger the appropriate mechanism, and show results and recovery actions. |

Implement and qualify restoration before enabling destructive platform writes. Test interruption at every journal transition and during partial boot/rootfs writes. Verify that Creality remains selected and bootable until confirmation, protected UDISK data is unchanged, and recovery restores the prior matching pair. Qualify K2 Plus and K2 Pro separately on physical hardware. Host tests and kexec alone do not qualify normal boot or recovery.

## Existing references

- [Boot lifecycle](boot-lifecycle.md) defines paired selectors and one-time boot behavior.
- [Firmware assembly](firmware-assembly.md) defines the rootfs container and artifact ownership.
- [Compatibility Check](../compatibility-check/README.md) defines first-install diagnostics that inform, but do not replace, the installed-system kexec trial.
- [Distribution architecture](https://github.com/carmanspb/k2-unlocked/blob/main/docs/distribution%20and%20updates/distribution.md) and [older update target](https://github.com/carmanspb/k2-unlocked/blob/main/docs/distribution%20and%20updates/updates.md) contain inactive-slot language that must be revised before implementation.
