# Manual installation files and cleanup

The manual A/B installer records its downloaded files so the owner can remove
them after accepting the installation. Startup services do not delete these files.
The distribution's [installation guide](https://k2unlocked.org/install.html#remove-installation-files)
provides the owner commands. The guide lives in [the website Markdown source](https://github.com/carmanspb/k2-unlocked/blob/main/site/content/get-k2-unlocked/02-install.md#remove-installation-files).

## Stock firmware requirements

The kernel trial and installer both require K2 Plus 1.1.5.5 or later, or K2 Pro
1.1.8.3 or later. Base K2 (F021) supports a one-time kernel trial on stock
board `CR0CN200400C10` with Creality **1.1.8.3 or later**. The same minimum
applies to structures 0 and 1 with either the ST7701 or NV3049 DSI panel.

The trial requires a matching stock device tree, an explicit panel ID and
a package with the dedicated K2 device tree. Other base K2 configurations
can collect a hardware report. Installation remains blocked on every base K2.

Run `python3 kernel-test.py --hardware-report` on any stock version for a
read-only inventory without a download. Blocked stock checks also print the
report. Use `--report` separately to restore a trial.

| Sampled stock package | Included CFS0 firmware | Normal status payload (0x0A) |
| --- | --- | --- |
| Plus 1.1.2.x through 1.1.4.x | 113 | 4 bytes |
| Plus 1.1.5.2 | 122 | 4 bytes |
| Plus 1.1.5.5 | 142 | 6 bytes |
| Pro and base K2 1.1.0.66 and 1.1.0.94 | 113 | 4 bytes |
| Pro and base K2 1.1.3.6 and 1.1.4.1 | 122 | 4 bytes |
| Pro and base K2 1.1.5.5 and 1.1.6.3 | G30/G32 142 | 6 bytes |
| Pro and base K2 1.1.6.7 and 1.1.6.7.2 | G30/G32 150 | 6 bytes |
| Plus 1.1.8.0 and 1.1.8.2, Pro and base K2 1.1.7.0, 1.1.7.1, 1.1.8.3 and 1.1.8.9 | G30 150, G32 153 | 6 bytes |

Klipper expects six bytes for normal status. The separate four-byte event
(0x30) remains valid. Version 142 is the earliest confirmed six-byte sample.
The Plus motor image also changed from 080 to 081 between 1.1.5.2 and 1.1.5.5.
The later Plus samples retain the same main, nozzle, motor and belt images
as 1.1.5.5, while RFID changed from 009 to 010.

Stock packages can contain images for several boards. They cannot establish
which firmware a connected accessory runs. Both tools warn when the stock
cache lists CFS0 113 or 122. Missing or stale cache entries cannot block a
trial or installation. Verify the connected CFS in stock Creality firmware.

### Why the Pro and base K2 thresholds differ

Creality lists shared CR0CN200400C10 packages for [Pro](https://www.creality.com/download/k2-series)
and [base K2](https://www.creality.com/download/k2-series-3d-printer).
Use the version inside sw-description. The filename ending in 1.1.8.91 reports 1.1.8.9.

| Pro F012 stock | Main MCU | Nozzle | Motor | Belt | RFID |
| --- | --- | --- | --- | --- | --- |
| 1.1.4.1 | G32 001 | G30 021 | 081 | 001 | 009 |
| 1.1.7.1 | G32 001 | G30 021 | 081 | 001 | 010 |
| 1.1.8.3 and 1.1.8.9 | G32 003 or G50 005 | G30 021 or G50 025 | 081 | 001 | 010 |

The 1.1.8.3 and 1.1.8.9 F012 binary sets match by SHA-256. 1.1.8.3 is
the first reviewed Pro image with both main MCU families and the NV3049
boot selector. The previous 1.1.8.0 threshold lacked a Pro package sample.

For base K2, 1.1.5.5 is the earliest sampled stock package with a verified
F021 configuration and both CFS0 142 images, byte-identical to the qualified
Plus 142 images. The configuration uses ttyS2 and ttyS3. The 1.1.8.3 bootloader
recognizes both supported DSI panel IDs. All reviewed shared packages from
1.1.5.5 through 1.1.8.9 contain the same stock Linux device tree, including the
RTC mapping, and the same paired A/B update layout. The 1.1.8.9 selector first
includes and explicitly selects the second F021 configuration for structure 1.
The common 1.1.8.3 kernel-trial threshold permits both recognized structures
subject to the existing live hardware and recovery checks; structure 1 on
1.1.8.3 is not confirmed by stock-package evidence. This is not a full printer
qualification. There is no dedicated F021 firmware directory in these images.
Do not assign Pro MCU versions to base K2. Inventory has no minimum version.

### Qualify an earlier K2 Pro stock version

1. Match the F012 board in the stock catalog to the selected configuration in
   `/etc/init.d/klipper`. Check the structure selector and active axis limits.
   Travel limits alone do not identify prototypes.
2. Compare the main, nozzle, motor, belt, RFID and CFS images under
   `/usr/share/klipper/fw` by path and SHA-256. Record the actual connected
   controller versions separately from the images in the package.
3. Load the embedded MCU identification dictionaries with Klipper's
   `MessageParser.process_identify`. Resolve required command and response
   formats by name on the controller that handles them. Compare pin names,
   clock and serial settings with the selected configuration. Numeric message
   IDs can vary by firmware.
4. Verify the bootloader supports the fitted LCD and validate the stock
   boot route, slot layout and recovery on a matching printer before lowering
   the installer threshold. Do not downgrade a printer to collect evidence.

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
