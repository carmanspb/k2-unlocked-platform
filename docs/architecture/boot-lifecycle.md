# Firmware boot lifecycle and recovery

Use this reference to determine which slot boots after a successful
installation, a failed check, or an interruption. The bootloader's persistent
selection and its one-time boot request are separate.

| Boot state | Persistent selection | Temporary request |
| --- | --- | --- |
| First installation | Stock Creality remains selected. | The installer stages the other slot, verifies readback, and requests one boot into it. |
| Update preparation | The current selection stays in place through preflight. | The updater starts the incoming package's maintenance environment. |
| Update writes | Maintenance selects and verifies the opposite slot before writing the installed K2 Unlocked slot. | The incoming firmware is requested only after both writes pass readback. |
| Confirmed boot | The boot checker selects the new firmware slot and verifies the selection. | The bootloader has consumed the one-time request. |

The updater checks package identity, backup, slot geometry, and image fit before
changing persistent slot selection. A changed kernel also goes through the
maintenance kernel and device-tree check before this point.

```mermaid
sequenceDiagram
    participant S as Installer or maintenance
    participant B as Bootloader
    participant C as Boot checker
    S->>S: Verify staged boot image and root filesystem
    S->>B: Arm one-time boot
    B->>B: Consume request and keep persistent fallback
    B->>C: Boot staged firmware with trial marker
    C->>C: Verify handoff, provisioning, and required service starts
    alt Checks pass
        C->>B: Set and verify persistent selection
    else Checks fail
        C->>C: Record reason and leave session running
    end
```

Slot handling uses the detected layout. The boot selection helper verifies
that both persistent selectors agree and that the factory geometry and
bootloader commands match the supported layout. Promotion writes the paired
selectors together and reads the result back.

A failed confirmation leaves the existing persistent selection in place.
A subsequent power cycle is expected to follow that selection once the
one-time request has been consumed. During an update, the opposite slot is
the fallback. Its contents depend on what the owner has installed there.
An early kernel hang can prevent the touchscreen and SSH from coming up.

See [boot layout](boot-layout.md) for storage and boot arguments,
[boot confirmation](boot-confirmation.md) for confirmation criteria, and
[recovery](../user-guide/kernel-compatibility.md#recovery) for recovery references.

## Implementation

The [boot selection helper](../../platform/services/platform/boot-selection)
owns the one-time request and paired persistent selectors. The
[update preparer](../../platform/update/update_prepare.py) prepares the
request and configuration backup. The
[boot selection tests](../../platform/tests/test_boot_selection.py) and
[maintenance storage tests](../../platform/tests/test_maintenance_storage.py)
cover those boundaries on the host.
