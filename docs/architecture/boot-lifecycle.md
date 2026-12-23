# Creality K2 Boot lifecycle and K2 Unlocked boot management

Use this reference to understand how Creality starts Linux, how K2 Unlocked
requests a one-time boot, and how cleanup restores the normal boot route.
It describes the supported eMMC A/B route, not every Creality bootloader or
board revision. For commands to investigate a failed trial, see
[Diagnose a leftover one-time boot request](../development/developer-boot-recovery.md).

## Slots, running firmware, and the saved default

The bootloader selects a kernel and root filesystem as a pair. A and B name
partition pairs, not firmware types: either can contain Creality or K2 Unlocked.
The factory partition layout stays intact.

| State | Meaning | Persistence |
| --- | --- | --- |
| `boot_partition` and `root_partition` | Matching kernel/rootfs selectors, such as `bootA` and `rootfsA` | Saved U-Boot environment; normal switching updates both together |
| Running slot | Root device received by Linux, checked against partition labels and mounts | Describes this boot; can differ from the saved default during a trial |
| `mmc_root` and `bootargs` | Resolved root device and arguments for the selected boot | Prepared in bootloader memory; saved values alone do not show what Linux receives |
| RTC flag | One-time request: clear `0x0` or armed `0x5f` on the qualified route | Remains armed until the bootloader consumes it; separate from saved selectors |
| Temporary handler | `boot_fastboot` and the `k2_compat_load` / `k2_compat_boot` helpers | Saved until verified cleanup restores or removes them |
| Developer boot intent | Baseline digest, device binding, target, exact handler, and restore values | Private journal on UDISK, used to validate cleanup |

The developer journal is stored at
`/mnt/UDISK/.k2-unlocked-minimal-trial/boot-intent.json` on the printer.
The `developer` name identifies the installer's boot-once route for both base
images and assembled firmware; it does not mean a separate bootloader.

## How Creality starts Linux

For the supported normal boot route:

1. U-Boot loads its saved environment and selects the matching boot/root pair.
2. Its eMMC setup resolves `root_partition` to a block device. On the supported
   layout, `rootfsA` maps to `/dev/mmcblk0p6` and `rootfsB` to `/dev/mmcblk0p7`.
3. In memory, U-Boot changes the normal command from `run setargs_nand boot_normal`
   to `run setargs_mmc boot_normal`. The saved command can still name NAND, and
   a saved `mmc_root` can still contain an old value.
4. `setargs_mmc` builds the command line using the resolved `mmc_root`, `init`,
   and `rdinit`. It does not specify `rootfstype`, so Linux detects the filesystem.
5. `boot_normal` reads the selected Android boot image with `sunxi_flash` and
   starts it with `bootm`. The image command line is appended to the prepared
   arguments, which reach Linux through the device tree's `/chosen/bootargs`.
6. Linux mounts the selected root and executes its init program. Stock Creality
   uses `init=/init`; that script executes `/sbin/init`. Creality's userspace
   prepares the writable overlay, mounts UDISK, and starts its services.

The bootloader supplies the initial root and entry point. It does not mount
all Linux directories or start printer applications. Creality's stock root is
SquashFS; its writable overlay and UDISK are shared storage outside the A/B pair.
Switching slots does not undo changes to that shared storage.

The effective command line is available at `/proc/cmdline`. Device-tree arguments
are available at `/sys/firmware/devicetree/base/chosen/bootargs`. Both can contain
serial numbers and network identifiers. Filter those fields before sharing
output; do not publish a complete environment dump.

## How installed K2 Unlocked starts

The shared K2 boot image appends `init=/sbin/init`. Linux uses the last `init=`
value, so this image-specific entry overrides the inherited Creality `/init`
without changing Creality's saved startup settings. Filesystem detection remains
with Linux.

In a packaged slot rootfs, the initial `/sbin/init` is the slot-container bootstrap.
It remounts the ext4 container read-write, mounts `base.squashfs` read-only and
`writable.ext4` read-write, and combines them as an overlay. It then switches to
the composed root and starts Alpine's `/sbin/init`. Alpine/OpenRC starts the
services included in the image. See the
[firmware assembly contract](firmware-assembly.md) for artifact ownership.

Installed K2 Unlocked does not require an initramfs for this path. Kernel support
for initramfs remains enabled for diagnostic and maintenance images.
`rdinit` selects an entry inside that early RAM filesystem; it is not the
installed system's `init` setting. With no such entry, Linux can log a nonfatal
missing-`rdinit` warning and continue to the real root. That warning alone does
not indicate a failed boot. See [Known boot warnings and rationale](../kernel/boot-warnings.md)
for the conditions under which this warning is accepted.

## How boot-once works

The installer preserves the saved default pair and uses Creality's existing
RTC-triggered temporary route. It does not replace the bootloader or automatically
promote a successful trial.

1. The installer verifies the running/default roles, model, partition geometry,
   package, idle state, and available legacy RTC arming interface. It writes and
   verifies the inactive kernel/rootfs pair.
2. Before changing the handler, it saves the developer intent, including the
   original environment digest and the exact fields needed for restoration.
3. It saves the two helpers and sets
   `boot_fastboot=run k2_compat_load k2_compat_boot boot_normal`,
   then arms the legacy RTC interface with `bootloader` and verifies `0x5f`.
   The saved default selectors remain unchanged.
4. On the requested boot, the bootloader consumes the RTC request and invokes
   the temporary handler instead of the normal default route.
5. The helper selects the candidate `boot_partition`, `root_partition`, and
   `mmc_root` in memory, runs the qualified `setargs_mmc` template, adds
   `k2_dev_origin=` naming the original default, and runs `boot_normal`.
   It does not save these candidate selectors or override init/filesystem type.
6. The boot image supplies `/sbin/init`, just as it does during permanent startup.
   After startup, the appropriate cleanup path verifies and restores the handler.

The stock parser separates commands with semicolons; it does not interpret
`&&` as command chaining. The first helper prepares the candidate selectors and
MMC arguments. The second only adds the trial marker. The outer `run` stops
when either helper fails, so `boot_normal` runs only after both succeed.

After the request is consumed, the next normal boot follows the saved default,
even if the trial failed before userspace could clean up the handler. The handler
text can remain installed without being selected again. A power cycle is a return
path only while the request has been consumed and the original bootloader,
default firmware, and required shared storage remain usable. It is not a
restoration of the overwritten inactive pair or a guarantee of recovery.

The normal-path rehearsal checks the same MMC template, boot command, and image
entry point as a permanent boot. It does not repeat bootloader initialization
that occurred before the temporary handler. Qualify permanent startup and
physical recovery separately.

## How handlers are cleaned up

Consuming the RTC request and cleaning the saved handler are different operations.
The bootloader consumes the request; userspace later removes the leftover
boot-environment redirection. Cleanup does not clear RTC registers, erase either
slot, or promote the candidate.

The image must include an automatic cleanup-service version that recognizes the
handler emitted by its Platform installer. The Python recovery helper and the Go
startup service are separate implementations; updating one does not update the other.

| Cleanup path | Responsibility |
| --- | --- |
| Assembled K2 Unlocked: `k2-boot-cleanup` | After local storage is mounted, validates the device-bound journal, restores the temporary environment fields, verifies readback, then removes the journal |
| Developer Boot: `k2-trial-storage` | Validates the mounted root and storage roles, protects the original pair, invokes `confirm-developer-boot`, and creates the temporary startup report; journal/staging cleanup is separate |
| Installer: `--clear-boot-once` | Restores a recognized consumed developer request using its saved journal, without installing, switching, or rebooting |
| Installer/switcher preflight | Reconciles saved developer state or an exact recognized leftover route before proceeding; unknown state is rejected |
| Compatibility Check: `--report` | Reconciles its diagnostic request, restores and verifies inactive payloads, saves the results ZIP, and removes the completed bundle and recovery files |

Compatibility-check file cleanup runs only after restoration and durable report
saving. It does not remove the shared parent folder or firmware installation
files. See [Cleanup after reporting](../development/compatibility-build.md#cleanup-after-reporting)
for retained results, interruption recovery, and cleanup exceptions.

For a device-bound developer journal, cleanup verifies the device identity,
expected mode/target, unchanged saved default, clear RTC flag, original environment
digest, and exact handler. It checks the environment again before restoring and
verifies readback afterward. The restored fields are `boot_fastboot=fastboot`
and removal of the two temporary helper variables; default selectors stay intact.
If the expected state is already restored, cleanup is safe to retry.

The Python recovery tools also recognize exact older developer handlers and
legacy journals through their baseline/route checks. Automatic service cleanup
requires a device-bound journal. A narrow installer preflight can clear an exact
known leftover route without a journal; it does not accept arbitrary handler
text. Missing evidence, changed state, or an unknown route requires investigation.
Do not work around those checks by editing the environment manually.

RTC reads prefer the stock `flag` attribute. Only an absent attribute permits
the qualified K2 Plus/Pro NVMEM fallback: a unique provider below the validated
RTC device, a 32-byte bank, and word 6 at byte offset 24. Failed reads, unknown
values, ambiguous providers, and unqualified hardware stop cleanup. Cleanup only reads this flag. The standalone firmware RAM installer can arm
a trial on mainline Linux after validating the same RTC mapping. It writes
only the four-byte boot request at offset 24 and checks the readback.
Other installers still require the legacy interface.

Developer startup writes `/run/k2-boot-once.json` when its confirmation path
runs. The report checks the root device, effective init, filesystem autodetection,
origin marker, and handler cleanup. It excludes the full command line and printer
identity. Copy it before rebooting because `/run` is temporary. Standard firmware's
cleanup service does not itself create this report. See the
[startup report and recovery commands](../development/developer-boot-recovery.md#direct-root-boot-arguments).

## Manual installation and slot selection

| Command | Writes firmware | Persistent selection | Reboot |
| --- | --- | --- | --- |
| No arguments | After eligibility and acknowledgment, writes the inactive pair for the selected mode | Trial: unchanged; permanent: new pair | Yes, after installation |
| `-h` or `--help` | No | Unchanged | No |
| `--boot-once` | Inactive kernel/rootfs pair | Unchanged | One boot into the new pair |
| `--clear-boot-once` | No | Unchanged | No. Clears a verified, consumed developer handler. |
| `--install` | Inactive kernel/rootfs pair | New pair selected after verified writes | Yes |

For installation, the running slot must also be the configured default.
If you are still running a one-time trial, either select the running slot
and reboot, or reboot back to the existing default before installing.

K2 System calls `/usr/bin/k2-switch --firmware get` to read the default and running firmware.
The same interface accepts `unlocked` or `creality` to save a verified default without a reboot.
It requires a recognized pair and a clear boot route. Saving through this interface does not
query printer readiness, motion, heater targets, or calibration state; it only changes the next
boot selection. Boot locks, staged-update checks, and selection readback still apply.

The package includes `k2-switch.py`. Full firmware restores a copy on UDISK at startup. Developer Boot uses the installer copy
so you can use it from either system. Run it in a terminal to view both slots
and choose which one boots by default. Press Enter to cancel. The list marks
the running and default slots and shows `Unknown` when an installed system
cannot be identified. Identity detection reads the slot contents without modifying them;
shared UDISK metadata does not determine a slot's identity.

```sh
python3 /mnt/UDISK/.k2-unlocked/tools/k2-switch.py
```

When Creality stock is running and is the default, and the other slot is
identified as K2 Unlocked, choose **1 Boot K2 Unlocked once**. Confirm to reboot
immediately using the existing one-time boot route. The following normal restart
boots Creality again.

For scripts, give the target explicitly.

```sh
python3 /mnt/UDISK/.k2-unlocked/tools/k2-switch.py --slot A
python3 /mnt/UDISK/.k2-unlocked/tools/k2-switch.py --slot B
python3 /mnt/UDISK/.k2-unlocked/tools/k2-switch.py --opposite
```

Choose one command. The switcher changes the default without writing either
slot image. In an interactive terminal, it then offers **1. Reboot now** or
**2. Reboot later**. Choosing 1 rechecks printer readiness before requesting a
reboot on full firmware; base-only Developer Boot skips the printer-service query. Choosing 2, Ctrl+C, or closed input leaves the saved selection in place
without rebooting. Invalid answers repeat the choice. Noninteractive calls save
the selection without prompting or rebooting.

`--opposite` is relative to the configured default. The selected slot boots
whatever was installed there.

For example, with A as the running and default slot:

1. Run `--boot-once` to install B and request a one-time boot.
2. Test B. The persistent selection remains A.
3. To retain B as the default, run the switcher with `--slot B` from either
   slot after the request is consumed.
4. If you do nothing, the next normal reboot follows the default A.

The process works in either direction when the printer passes the K2 Plus or K2 Pro model and storage checks. A normal reboot doesn't restore the
inactive slot's previous contents. The installer verifies package hashes,
partition geometry, printer readiness, completed writes and boot-selection
readback, but doesn't compare an already installed writable filesystem
against the original image when switching slots.

## Compatibility and maintenance paths

The [Compatibility Check](../compatibility-check/README.md) has a separate
SquashFS diagnostic userspace, explicit diagnostic arguments, its own evidence
and return workflow, and inactive-payload backup/restoration. Its handler is not
a developer installation handler. Repeated identical image/handler init entries
are accepted; conflicting values are rejected.

Maintenance uses an initramfs entry to run the update handoff. Keep its RTC,
argument, and root-selection policy separate from direct-root installation.
See [signed maintenance updates](firmware-assembly.md#separate-signed-maintenance-updates).

An ordinary installation replaces the inactive pair and leaves it installed
after returning to the default. A slot switch changes only the paired selectors,
using the redundant boot-environment transaction and readback; it does not
reinstall firmware or restore shared data.

## Source and validation references

- [Boot selection helper](../../platform/update/boot-selection): qualified routes,
  RTC reads, saved selectors, journal restoration, and startup reporting.
- [Installer](../../platform/slot-trial/k2-install.py) and
  [slot switcher](../../platform/slot-trial/k2-switch.py): installation and manual selection.
- [Slot-container bootstrap](../../platform/build/support/slot-overlay-init.c)
  and [developer trial storage](../../platform/slot-trial/trial-storage): root and startup handoff.
- [Automatic cleanup service](https://github.com/carmanspb/k2-unlocked-platform-services/blob/main/docs/k2-boot-cleanup.md): assembled-firmware cleanup.
- [Boot selection tests](../../platform/tests/test_boot_selection.py),
  [installer tests](../../platform/tests/test_installer.py), and
  [compatibility startup tests](../../compatibility-check/tests/test_shared_transaction.py).
- [Boot-image memory layout](boot-layout.md),
  [host layout validation](../development/boot-layout-validation.md), and
  [hardware qualification](../development/kernel-validation.md).


## Installation-file cleanup

Boot-handler reconciliation and deletion of installation downloads are separate
operations. Startup services retain the download. The packaged `k2-cleanup.py`
command removes recorded installation files only on an explicit owner request,
after validating the running/default roles and reconciling recognized consumed
boot state. It does not switch slots or reboot. See
[Manual installation files and cleanup](../development/installation-files.md).
