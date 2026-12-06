# Firmware boot lifecycle and recovery

The bootloader tracks a persistent default slot separately from the running
slot and any temporary one-time boot request. The shared A/B installer,
`k2-install.py`, uses these three values for Developer Boot and assembled
firmware. It does not automatically promote a successful trial.

## Manual firmware installation

| Command | Writes firmware | Persistent selection | Reboot |
| --- | --- | --- | --- |
| No arguments, `-h`, or `--help` | No | Unchanged | No |
| `--boot-once` | Inactive kernel/rootfs pair | Unchanged | One boot into the new pair |
| `--clear-boot-once` | No | Unchanged | No. Clears a verified, consumed developer handler. |
| `--switch` | No | Opposite of the configured default | No |
| `--install` | Inactive kernel/rootfs pair | New pair selected after verified writes | Yes |

For installation, the running slot must also be the configured default.
If you are still running a one-time trial, either switch the default to the
running slot and reboot, or reboot back to the existing default before installing.

For example, with A as the running and default slot:

1. Run `--boot-once` to install B and request a one-time boot.
2. Test B. The persistent selection remains A.
3. If you want to retain B as the default, run `--switch` from either B
   or A after the request is consumed.
4. If you do nothing, the next normal reboot follows the default A.

The process works in either direction on the qualified K2 Plus layout. A normal reboot doesn't restore the
inactive slot's previous contents. The installer verifies package hashes,
partition geometry, printer readiness, completed writes and boot-selection
readback, but doesn't compare an already installed writable filesystem
against the original image when switching slots.

The bootloader consumes the one-time RTC request. After storage startup,
K2 Unlocked verifies the saved developer boot intent and clears its temporary
handler. If stock returns first, the compatibility preflight can clear an
exact, consumed developer handler. The installer also checks for a leftover
handler and cleans up its staged Wi-Fi profile on its next operation.
See [Diagnose a leftover one-time boot request](../development/developer-boot-recovery.md).

## Separate update and compatibility workflows

The signed maintenance updater uses its own handoff, configuration backup,
boot trial and [automatic confirmation](boot-confirmation.md). During an
update, maintenance verifies and selects a fallback before writing the
installed K2 Unlocked pair. It requests a boot only after both writes pass
readback. A successful confirmation selects the incoming firmware; a
failed confirmation leaves the fallback selected. Those controls
are not part of manual `k2-install.py --boot-once` or `--switch`.

The [Compatibility Check](../compatibility-check/README.md) is a separate
diagnostic procedure. It backs up and restores the inactive payloads and
verifies the restoration. An ordinary firmware installation instead replaces
the inactive pair and retains the existing default as the available fallback.

A slot switch does not reverse shared UDISK or configuration changes.
Arrange a recovery path before a physical trial; an early kernel failure can
prevent SSH and the touchscreen from starting. See [boot layout](boot-layout.md)
and the [hardware validation guide](../development/kernel-validation.md).

## Implementation

- [Installer](../../platform/slot-trial/k2-install.py): manual A/B installation
  and switching.
- [Boot selection helper](../../platform/update/boot-selection): temporary
  requests, paired persistent selectors, and readback.
- [Installer tests](../../platform/tests/test_installer.py): running/default
  slot distinctions, write ordering, and consumed-handler handling.
- [Update preparer](../../platform/update/update_prepare.py): separate
  maintenance update and configuration backup.
- [Boot selection tests](../../platform/tests/test_boot_selection.py) and
  [maintenance storage tests](../../platform/tests/test_maintenance_storage.py):
  shared boot and update safeguards.
