# Manual installation files and cleanup

The manual A/B installer records its downloaded files so the owner can remove
them after accepting the installation. Startup services do not delete these files.
The distribution's [installation guide](https://k2unlocked.org/install.html#remove-installation-files)
provides the owner commands. The guide lives in [the website Markdown source](https://github.com/carmanspb/k2-unlocked/blob/main/site/content/get-k2-unlocked/02-install.md#remove-installation-files).

## Stock firmware requirements

The installer accepts K2 Plus from 1.1.5.5 and K2 Pro from 1.1.8.0.
These are installer thresholds. A package can contain firmware for several board
revisions. The files alone cannot identify which image a particular printer runs.

### K2 Pro controller history

The comparison used the F012 images under `/usr/share/klipper/fw` in 14 Creality
stock packages. Compare SHA-256 by relative path, including the motor subdirectory.
The G30 nozzle image stayed at 021 and the belt image at 001 across the sample.

| Stock packages | Main MCU | Motor | RFID | CFS command IDs |
| --- | --- | --- | --- | --- |
| 1.1.0.53, 1.1.0.66 | G32 001 | 002.040 | 009 | 19 |
| 1.1.0.94 | G32 001 | 002.071 | 009 | 19 |
| 1.1.3.6, 1.1.3.8 | G32 001 | 002.080 | 009 | 20 |
| 1.1.4.1, 1.1.5.5, 1.1.6.3 | G32 001 | 002.081 | 009 | 20 |
| 1.1.6.7, 1.1.6.7.2 | G32 001 | 002.081 | 009 | 25 |
| 1.1.7.0, 1.1.7.1 | G32 001 | 002.081 | 010 | 25 |
| 1.1.8.3, 1.1.8.9 | G32 003 and G50 005 | 002.081 | 010 | 25 |

The last two packages also include a G50 025 nozzle image. No 1.1.8.0
package was available in this sample. Keep the existing Pro floor until the
older G32 controller has been qualified. Stock Klipper's compiled box wrapper
retained the shared command numbers. From 1.1.6.7 onward, 13 mocked send
calls also matched. This does not verify replies, timing or operation on a CFS.

## File layout

```text
/mnt/UDISK/
├── k2-unlocked/
│   └── installation/                 # Removed by explicit cleanup
│       ├── setup.py                  # Distribution download launcher
│       ├── package/                  # Verified firmware ZIP contents
│       │   ├── boot.img
│       │   ├── rootfs.ext4
│       │   ├── manifest.json
│       │   ├── k2-install.py
│       │   ├── k2-switch.py
│       │   ├── k2-cleanup.py
│       │   ├── README.md
│       │   └── licenses/
│       └── .download-*/              # Marked download or tool staging
├── .k2-unlocked/
│   ├── tools/
│   │   ├── k2-switch.py              # Kept for firmware selection
│   │   └── k2-cleanup.py             # Kept for retries and later installations
│   └── system/platform/
│       └── installation/
│           └── receipt.json          # Kept; compact after cleanup
├── .k2-unlocked-minimal-trial/        # Existing boot-journal contract
└── .k2-unlocked-minimal-trial.lock    # Existing shared boot-operation lock
```

The boot journal stays at its existing location because the startup service and
boot tools consume that contract. Cleanup reconciles a recognized consumed
journal and removes its completed directory. The shared lock file stays in place;
unlinking an active lock could allow two processes to lock different inodes.
No slot is permanently assigned to Creality or K2 Unlocked.

Temporary boot-environment helpers under `/tmp` are RAM-backed and removed by
their context manager or reboot. Radio firmware staging remains with the
persistent Wi-Fi configuration; it is not installation rubbish.

## Package and receipt

Both Developer Boot and distribution firmware packages include standalone
`k2-cleanup.py`, generated from Platform sources with the same embedded installer
helpers as the switcher. The distribution must require the cleanup builder from
its selected Platform tools artifact.

Manual installation uses the managed `installation/package` directory. Copy
locally prepared packages there before invoking the installer; arbitrary source
directories are rejected. Setup holds a directory lock while downloading.
The installer holds that workspace lock and the existing boot-operation lock
while writing and selecting firmware.

Before writing firmware, the installer inventories regular, owned package files,
checks the payload hashes, and saves their hashes, package manifest identity,
kernel release, source slot, and target slot. The receipt phase progresses from
`preparing` to `installed`. An interrupted installation may retry the same package;
a different unfinished installation is retained for recovery.

First-boot provisioning recognizes only the known installer receipt and protected
tools as valid staging. They do not prevent initial system settings from being
created, and existing configured systems are not treated as fresh installations.

## Explicit cleanup

The normal command requires the installed target to be both running and selected
as the default, with the expected kernel and no Developer Boot origin argument.
The owner must reboot normally after accepting a one-time trial. With
`--discard-trial`, cleanup instead requires the original source to be running as
the default. That option removes downloads; it does not uninstall K2 Unlocked or
restore overwritten inactive payloads.

Cleanup holds the boot-operation lock, update-state lock when present, and
workspace lock. It refuses pending updates, active one-time requests,
unrecognized recovery state, changed package files, unknown entries, symlinks,
hardlinks, or unsafe ownership. Recognized consumed boot state is reconciled by
the existing device-bound restoration helper before deletion.

Before deleting files, cleanup saves the `cleaning` phase durably. A retry accepts
already removed inventory entries, checks every remaining file, and continues.
Marked abandoned download/tool workspaces are removed explicitly as part of the
same cleanup. Unmarked or unrecognized staging is retained for inspection.

After deletion, the compact `cleaned` receipt retains the kernel release, source
and target roles, and package manifest checksum. Repeating cleanup is safe. The
shared parent, installed slots, printer data, calibration, configuration, SSH
identity, Wi-Fi data, switching tools, compatibility-check results, and firmware
update buffers remain outside the deletion scope.
