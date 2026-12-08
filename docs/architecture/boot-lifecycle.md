# Firmware boot lifecycle and recovery

The bootloader tracks a persistent default slot separately from the running
slot and any temporary one-time boot request. The shared A/B installer,
`k2-install.py`, uses these three values for Developer Boot and assembled
firmware. It does not automatically promote a successful trial.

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

The package includes `k2-switch.py`. The installer places a copy on UDISK
so you can use it from either system. Run it in a terminal to view both slots
and choose which one boots by default. Press Enter to cancel. The list marks
the running and default slots and shows `Unknown` when an installed system
cannot be identified. The switcher reads slot identity without writing to either
slot or using shared UDISK data.

```sh
python3 /mnt/UDISK/.k2-unlocked/tools/k2-switch.py
```

For scripts, give the target explicitly.

```sh
python3 /mnt/UDISK/.k2-unlocked/tools/k2-switch.py --slot A
python3 /mnt/UDISK/.k2-unlocked/tools/k2-switch.py --slot B
python3 /mnt/UDISK/.k2-unlocked/tools/k2-switch.py --opposite
```

Choose one command. The switcher changes the default without writing either
slot image or rebooting. `--opposite` is relative to the configured default.
The selected slot boots whatever was installed there.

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

The bootloader consumes the one-time RTC request. In standard firmware,
`k2-boot-cleanup` checks persistent storage on startup and clears a verified
consumed handler, including one left by an earlier boot. Developer Boot uses
`k2-trial-storage` for cleanup during the local trial. If Creality starts
first, the compatibility preflight can clear a matching consumed handler.
The next installer operation also cleans up any leftover staging files.
See [Diagnose a leftover one-time boot request](../development/developer-boot-recovery.md).

## Compatibility workflow

The [Compatibility Check](../compatibility-check/README.md) is a separate
diagnostic procedure. It backs up and restores the inactive payloads and
verifies the restoration. An ordinary firmware installation instead replaces
the inactive pair and retains the existing default as the available fallback.

A slot switch does not reverse shared UDISK or configuration changes.
Arrange a recovery path before a physical trial; an early kernel failure can
prevent SSH and the touchscreen from starting. See [boot layout](boot-layout.md)
and the [hardware validation guide](../development/kernel-validation.md).

## Implementation

- [Installer](../../platform/slot-trial/k2-install.py): manual A/B installation.
- [Slot switcher](../../platform/slot-trial/k2-switch.py): select the default slot.
- [Boot selection helper](../../platform/update/boot-selection): temporary
  requests, paired persistent selectors, and readback.
- [Installer tests](../../platform/tests/test_installer.py): running/default
  slot distinctions, write ordering, and consumed-handler handling.
- [Boot selection tests](../../platform/tests/test_boot_selection.py) and
  [maintenance storage tests](../../platform/tests/test_maintenance_storage.py):
  shared boot and update safeguards.

## Normal startup and boot-once rehearsal

Creality prepares the eMMC root device from the selected root partition and
uses its MMC argument template during normal startup. The shared K2 boot image
appends `init=/sbin/init`; filesystem detection remains with Linux. Installed
K2 startup does not require an initramfs. Diagnostic and maintenance images
retain initramfs support.

The developer one-time handler selects the candidate pair and its MMC root
only in memory, then runs the same qualified MMC template and normal boot
command. It preserves the saved default selectors and uses the consumed RTC
request for return on the next boot. Slot letters identify partition pairs,
not firmware identity.

Read the [startup report](../development/developer-boot-recovery.md#direct-root-boot-arguments)
to compare received arguments and handler cleanup. The rehearsal does not repeat
all earlier bootloader initialization; qualify permanent boot separately on
hardware. An inherited missing-`rdinit` warning is nonfatal for direct-root boot.
