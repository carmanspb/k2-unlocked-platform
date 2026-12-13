# Installed update mechanism

**Status: design proposal, checked against Platform `develop` on 2026-12-13.**
This is an execution design for printers that already run K2 Unlocked. It is
not a claim that the end-to-end update works today. First installation and
the coordinator that discovers, presents, approves, and starts updates are
separate work.

## Purpose and release model

Existing users receive compatible application and service changes promptly
from the signed APK feed. Every K2 Unlocked distribution release also
assembles a complete installable image with the approved component versions
for new users. Consolidating APK changes into that image does **not** require
an existing user to rewrite its kernel or rootfs. The updater coordinator will
decide which mechanism to invoke; the mechanisms themselves must verify that
the requested path is compatible with the installed system.

| Mechanism | Use when | Firmware partition writes |
| --- | --- | --- |
| APK transaction | Approved package combination supports the installed Platform base | None |
| Platform transaction | Kernel, base image, or Platform compatibility contract must change | K2 Unlocked boot/rootfs pair only |

Stable APKs use `k2unlocked`; beta APKs use `dev.k2unlocked`. The device
has one distribution channel for Platform and APKs. Package Feed already
builds a signed snapshot for a selected Platform major and channel and records
supported Platform bases and dependencies. A package that needs a newer
Platform must be blocked until that Platform update completes, with the
prerequisite reported to the coordinator. APK availability and a complete K2
Unlocked release are separate publication and installation concepts.

## Storage and boot invariants

- A and B are **partition pairs**, not firmware types. Identify the running
  K2 Unlocked pair and the verified Creality pair from partition labels,
  installed identity, and the saved boot environment. Do not assume a fixed
  letter.
- Never write Creality's boot/rootfs pair, the partition table, bootloader,
  factory identity, stock overlay, or protected UDISK state.
- K2 Unlocked's 300 MiB rootfs partition contains an ext4 slot container with
  `base.squashfs` and `writable.ext4`. It cannot hold the rollback copy.
  Back up the complete matching K2 Unlocked boot/rootfs pair to restricted
  UDISK storage, with hashes and a durable journal.
- Change `boot_partition` and `root_partition` as a verified pair using
  the qualified redundant U-Boot environment transaction. Do not infer the
  next boot from a saved `mmc_root` alone. Reconcile any consumed one-time
  handler before arming another.
- **Before the first K2 Unlocked partition write**, select and read back
  Creality as the saved default. Keep it selected through write and trial.
  Promote K2 Unlocked only after successful candidate confirmation.
- A one-time boot into the candidate must not alter the Creality default.
  An unconsumed RTC request is not proof that the next boot will be Creality;
  check and reconcile it during recovery.
- Never delete the UDISK backup or pending package merely because a write
  finished or a candidate booted. Confirmation and verified cleanup are
  separate journal transitions.

### Boot-state timeline

| Point | Running system | Saved default | K2 Unlocked pair | Next action |
| --- | --- | --- | --- | --- |
| Start | K2 Unlocked | K2 Unlocked | Old, healthy | Preflight |
| After verified backup | K2 Unlocked | K2 Unlocked | Old, healthy | Select Creality |
| Before/during destructive write | RAM maintenance | Creality | Old, partial, or new | Write/readback or recover |
| After candidate one-time request | Creality or RAM maintenance | Creality | New, verified bytes | Trial boot once |
| Candidate trial | New K2 Unlocked | Creality | New | Check health and boot route |
| Confirmed | New K2 Unlocked | New K2 Unlocked | New | Retire backup |
| Failure before confirmation | Creality on normal boot, subject to one-time request reconciliation | Creality | May be incomplete | Restore old pair from UDISK |

The Creality default protects the *normal boot route*. A damaged candidate
must not be retried automatically. A recovery command or helper running from
Creality must restore and verify the previous pair before it can be selected.
The way that helper is launched is still an implementation decision.

## Platform workflow

```mermaid
flowchart TD
    A[Request with signed release identity] --> B[Verify model, channel, installed identity, payloads and space]
    B -->|reject| X[No firmware writes; report]
    B --> C{Candidate kernel changed?}
    C -->|yes| D[Kexec diagnostic trial]
    D -->|required check fails or inconclusive| X
    C -->|no| E[Back up old K2 pair to UDISK]
    D -->|passes and returns| E
    E -->|backup/readback fails| X
    E --> F[Select and verify Creality as saved default]
    F -->|fails| X
    F --> G[Enter authenticated RAM maintenance]
    G --> H[Write and verify K2 boot image]
    H --> I[Write and verify K2 rootfs]
    G -->|failure| R[Retain journal and backup; boot Creality]
    H -->|failure| R
    I -->|failure| R
    I --> J[Arm one-time candidate boot]
    J -->|failure| R
    J --> K[Candidate boots via U-Boot]
    K -->|boot or health failure| R
    K --> L[Check kernel, rootfs, services, printer readiness and boot state]
    L -->|failure| R
    L --> M[Select and verify K2 as saved default]
    M -->|failure| R
    M --> N[Record confirmation; retire backups; retain report]
    R --> O[Restore and verify old K2 pair from Creality]
    O -->|restore fails| P[Stay on Creality; preserve evidence and backup]
    O -->|restored| Q[Old K2 available; selection requires verified recovery]
```

### Stage contract

| Stage | Required evidence before advancing | Durable state |
| --- | --- | --- |
| 0. Accept | Signature, exact manifest and payload hashes, model/board, channel, supported-from version, current kernel/rootfs/package identity, protected storage and space, idle printer, exclusive lock | Request identity; no partition write |
| 1. Candidate kernel | On a kernel change, kexec into a bounded diagnostic runtime; check exact kernel and device tree, CPUs, memory/reservations, logs, read-only UDISK, network and available display/input/devices; verify report and return route | Result tied to candidate image digest |
| 2. Backup | Read complete old boot/rootfs bytes from the identified K2 pair; write UDISK copies; hash and read back; record old identity and partition map | Verified recovery payloads and journal |
| 3. Fallback | Validate Creality pair and normal boot route; atomically select paired Creality selectors and read back; verify no unrelated environment change | Creality saved as default |
| 4. Maintenance | Enter qualified RAM root, authenticate signed runner and staged payloads, recheck partition map, unmounted targets, default selection and request | Journal names exact target and payload |
| 5. Write | Write boot and rootfs to the K2 pair only; read back exact written lengths and hashes; sync writes and journal transitions | Each payload marked verified separately |
| 6. Trial | Arm one-time candidate boot; reconcile the handler when consumed; verify the bootloader-started kernel, modules and new rootfs | Trial handoff and boot evidence |
| 7. Confirm | Check UDISK mounts, settings, networking, required services and printer-control readiness; select K2 default and read back | Confirmed release identity |
| 8. Cleanup | Retire verified backup and staged payloads only after confirmation and recovery bookkeeping | Bounded result report |

The kexec diagnostic is **not** the first-install Compatibility Check. It
reuses applicable checks, but it does not test U-Boot loading the new image
or starting the new rootfs. Physical touchscreen taps are optional; record
them as unverified when absent. A rootfs-only update with the exact installed
kernel can skip a redundant kernel trial, while still requiring the candidate
normal-boot trial. These are mechanism rules; the coordinator's triggering
policy is out of scope.

### Failure and rollback rules

| Failure point | Required handling | Boot and data result |
| --- | --- | --- |
| Invalid signature, unsupported model/base, low space, busy printer, failed kexec check | Stop before partition writes; report the exact failed gate | Old K2 remains intact and selected |
| Backup missing, incomplete, or hash mismatch | Stop; do not select fallback or write; retain evidence for inspection | Old K2 remains intact and selected |
| Creality selection/readback fails | Stop before writes; reconcile the boot environment | Old K2 intact; next boot must be inspected, not guessed |
| RAM maintenance authentication or target guard fails | Stop and report; do not write; do not auto-promote K2 | Creality remains saved default if fallback stage completed |
| Power loss or error during boot/rootfs write | Do not boot partial K2; keep journal and UDISK backup | Normal boot goes to Creality after any pending one-time request is reconciled; restore old K2 from backup |
| Write readback mismatch | Treat candidate as invalid; retain backup and package; restore old pair | Creality stays default until verified restoration |
| One-time request fails to arm or remains unconsumed | Reconcile exact journal and RTC state; do not assume the next boot target | Creality default remains, but request state must be inspected |
| Candidate fails to boot or times out | Do not retry it automatically; return to Creality and restore old pair | Shared UDISK state may still need migration rollback |
| Candidate boots but health check fails | Keep Creality default; restore matching old pair and any explicitly migrated shared state | Old K2 is selectable only after recovery verifies it |
| K2 default promotion fails | Preserve backup; reconcile paired selectors and environment readback | Do not mark update confirmed |
| Backup cleanup fails after confirmation | Keep confirmed new system and retry cleanup safely | Do not delete an unverified or still-needed backup |
| Extra user APK cannot be reinstalled | Report the package and reason; do not fail an otherwise healthy Platform update | New K2 remains active; old overlay remains in backup until confirmation |
| Recovery restore fails | Remain on Creality; keep backup, journal and report; require manual repair | Never select an unverified K2 pair |

The recovery tool must validate its own execution environment, the durable
request, backup hashes, partition map, and current default before writing. It
must verify both restored payloads and reconcile the RTC handler before
offering K2 as a boot target. A UDISK copy alone is not rollback.

## Writable overlay and additional apps

A new full image supplies a coherent SquashFS base, APK database, approved
packages, and matching modules. Copying the old writable overlay wholesale
could shadow updated libraries, services, or package metadata. The default
plan is a fresh overlay with the new image. Inventory additional user-installed
APKs (name, version, source and dependencies) before replacement, then
reinstall compatible ones from verified packages after core health checks.
Failure to restore one of these apps is reported but does not reverse a healthy
Platform update. Keep the old overlay in the UDISK backup until confirmation.
Other user changes live on UDISK; arbitrary unmanaged rootfs edits are not
promised migration without an explicit rule.

## Current maintenance path: exact slot sequence and limits

The Platform `develop` code currently expresses this **intended** sequence.
It does not establish that an end-to-end updater is runnable, because its
referenced transaction and manifest modules are absent.

| Step | Current source and enforced condition | Consequence |
| --- | --- | --- |
| 1. Arm maintenance | `boot-selection.arm_one_shot(..., mode="maintenance")` requires the saved selected slot to equal the requested maintenance slot. `update_boot.py` journals and arms that one-time RTC route. | The maintenance target starts as the selected, installed K2 Unlocked slot. It is **not** the inactive slot. |
| 2. Enter RAM | `maintenance-bootstrap.py` checks `k2_maintenance=1`, the root argument for that slot, the UDISK device and staged signed runner. `maintenance_storage.py` also requires an isolated RAM root. | The installed K2 rootfs can be unmounted before it is overwritten. |
| 3. Select fallback | `maintenance_runtime.select_fallback()` computes the other letter (`A → B` or `B → A`) and calls `boot-selection.promote()`, which writes paired selectors and reads them back. | The saved default becomes the **opposite pair**. This code does not identify its contents as Creality or prove it boots. |
| 4. Write target | `maintenance_storage._guard()` requires the write target to equal the installed slot, requires the fallback to be the opposite slot, checks partition geometry and unmounted/unused payload devices, and requires RAM maintenance arguments. `write_and_verify()` refuses a write to the selected fallback. | Boot and rootfs writes are directed at the installed K2 pair, while the opposite pair is protected from these writes. |
| 5. Arm trial | `maintenance_runtime.arm_trial()` requires the target to remain the installed slot, and `UpdateBoot` journals a one-time trial request. | The proposed next boot tests the rewritten K2 pair while the opposite pair remains saved as default. |

These guards are valuable, but they are **slot-role guards**, not firmware
identity or recovery guarantees. The code currently relies on
`opposite(installed_slot)` as its fallback rule. For this design, the
fallback preflight must additionally prove that the opposite pair is the
preserved Creality installation, verify both its boot and rootfs identities
and the qualified normal boot route, and record that evidence before
promotion or any K2 write. If the opposite pair is unknown, damaged, or
another K2 Unlocked installation, stop before writing. The transaction must
also make and verify a complete UDISK backup of the K2 pair and provide a
restore operation executable from Creality. Paired-selector readback proves
the environment change was saved; it does not prove the selected OS can boot.

The current sources do **not** contain a complete installed-slot backup
and restore transaction. `maintenance_main.py` imports
`maintenance_transaction.py` and `update_manifest.py`, while
`maintenance-bootstrap.py` expects the former in its signed runner; neither
module exists on Platform `develop` at this review date. Consequently the
steps above describe guards and interfaces visible in source, not a tested
production update or an available power-loss rollback.

## Current code versus required implementation

The existing Platform code provides useful building blocks and already aims to
write the **installed K2 Unlocked slot**, after selecting the opposite slot as
the saved fallback. The gap is that the fallback is chosen by slot letter,
not proven to be Creality, and the end-to-end transaction is incomplete.

| Existing source | Current behavior | Work for this design |
| --- | --- | --- |
| [`boot-selection`](../../platform/update/boot-selection) | Reads paired selectors, promotes a pair with redundant-environment readback, and arms/reconciles RTC one-time routes. Its maintenance request currently requires the selected slot to equal the target. | Keep its paired-selector and one-time machinery; prove the opposite pair is Creality before promotion and define journaled switch, trial, and recovery order. |
| [`maintenance_storage.py`](../../platform/update/maintenance_storage.py) | Requires RAM root, validates partition map and unmounted targets, and refuses writing the selected fallback. | Retain these guards; bind the overwrite target to the identified installed K2 pair and the fallback to independently verified Creality. |
| [`maintenance-bootstrap.py`](../../platform/update/maintenance-bootstrap.py) | Mounts UDISK with restricted options, authenticates a staged signed runner, and loads it into RAM. | Extend request and journal semantics for complete boot/rootfs backups and Creality-default state. |
| [`maintenance_runtime.py`](../../platform/update/maintenance_runtime.py) | Exposes target writes, fallback selection, one-time trial and settings-backup checks to a transaction runner. Its fallback is simply the opposite letter. | Verify the opposite pair is intact Creality, not merely the other letter; add a restore path runnable from Creality. |
| [`update_boot.py`](../../platform/update/update_boot.py), [`update_report.py`](../../platform/update/update_report.py) | Journal/reconcile one-time requests and produce bounded failure reports. | Extend report stages to backup, kexec trial, restore and confirmation. |
| [`first_install.py`](../../platform/update/first_install.py), [`stock_dispatch.py`](../../platform/update/stock_dispatch.py) | Guard stock-side first installation and its retry route. | Keep first installation separate; reuse only audited primitives. |
| [Compatibility Check](../compatibility-check/README.md) | Boots a diagnostic kernel from stock by staging the inactive pair, then restores it. | Reuse applicable checks and result rules, not its inactive-slot staging or first-install workflow. |

The current `maintenance_main.py` imports `maintenance_transaction.py` and
`update_manifest.py`, and the bootstrap expects a signed runner containing
`maintenance_transaction.py`; those modules are not present on Platform
`develop` at the review date. The executable platform transaction therefore
cannot be described as complete. The existing report stages
(`select-fallback`, `write-boot`, `write-rootfs`, `arm-trial`) describe
an installed-slot overwrite flow. They do not establish that the opposite
slot is Creality or implement the boot/rootfs backup and restore contract above. Existing [distribution update guidance](https://github.com/carmanspb/k2-unlocked/blob/main/docs/distribution%20and%20updates/updates.md)
also says to write the inactive slot; reconcile it with this design before
shipping updates.

## Implementation order and acceptance

1. Define signed release classification and on-device installed identities,
   including the difference between APK-only and Platform-required updates.
2. Build and test the Creality-side recovery entry point and complete UDISK
   backup/restore journal **before** enabling K2 partition overwrite.
3. Adapt boot-selection and maintenance guards for the verified
   Creality-default/K2-target pair. Add interruption tests around every
   environment and RTC transition.
4. Implement the installed-system kexec diagnostic using applicable current
   Compatibility Check checks; bind results to exact candidate bytes.
5. Implement authenticated RAM write, per-payload readback, one-time candidate
   boot, timeout, health confirmation, and backup retirement.
6. Implement extra-APK inventory/reinstallation and report partial app
   restoration separately from core Platform health.
7. Qualify K2 Plus and K2 Pro separately. Exercise power loss during each
   write, failed candidate boot, failed health, interrupted restoration, and
   normal return to Creality. Host tests and kexec do not establish physical
   bootloader or recovery behavior.

Platform owns the kernel, storage, boot, maintenance and restoration
primitives. K2 Unlocked owns distribution assembly and signed update
classification. Package Feed owns signed APK snapshots and compatibility
metadata. Platform Services supplies health and settings integration. The
future coordinator owns discovery, notification, approval and triggering.

## Related contracts

- [Boot lifecycle](boot-lifecycle.md)
- [Firmware assembly](firmware-assembly.md)
- [Hardware validation routes](../development/kernel-validation.md)
- [Package Feed](https://github.com/carmanspb/k2-unlocked-package-feed/blob/main/docs/apk-packaging/README.md)
