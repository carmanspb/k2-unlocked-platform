# Platform storage integration

The [firmware assembly layout](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/firmware-assembly-layout.md) defines installed paths.
The [folder permissions reference](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/folder-permissions.md) defines ownership and modes.
See the [Platform Services overview](https://github.com/carmanspb/k2-unlocked-platform-services/blob/main/docs/services-overview.md) for the intended directory
repair, settings provisioning, and persistent state behavior.

## Storage handoff

For images built with the storage activation handoff, firmware assembly
supplies the root-owned `/usr/libexec/k2-unlocked/storage-activate` helper.
Platform validates its handoff under `/run/k2-unlocked/storage/` before
using the supplied hostname, network configuration, or private SSH state.
Use the OpenRC definitions from the image being inspected to verify that handoff.

Platform also configures nginx's writable request and upstream temporary
paths so it can run from a read-only root filesystem. See
[Application service integration](../development/application-service-integration.md)
for service accounts.

## Developer Boot Wi-Fi staging

Developer Boot separates radio inputs from connection settings. Radio firmware
already installed for the system does not identify which SSID or credentials
to use. The installer derives the connection profile from the running firmware's
current Wi-Fi association when one exists. Radio and connection preparation both
prefer `/run/k2-unlocked/wpa_supplicant.conf`, falling back to stock firmware's
`/etc/wifi/wpa_supplicant/wpa_supplicant.conf`. This supports installation from
either Creality or K2 Unlocked. An absent radio or disconnected
Wi-Fi leaves the Ethernet baseline in place without staging a connection
profile. Credentials are provisioned on the printer rather than embedded in
downloadable images.

| Data | Location | Responsibility |
| --- | --- | --- |
| Staged connection profile | `/mnt/UDISK/.k2-unlocked/system/platform/wifi/staged` | Installer publication; `k2-dev-wifi` startup input |
| Profile fingerprints | `/mnt/UDISK/.k2-unlocked-minimal-trial/wifi-profile.json` | Installer ownership and cleanup journal |

`prepare_radio_inputs()` in the [installer](../../platform/slot-trial/k2-install.py)
collects the connection separately from the normal radio bundle.
`stage_radio_inputs()` saves the journal before publishing the profile.
[Wi-Fi staging helpers](../../platform/slot-trial/stock_wifi.py) publish the
complete bundle through a private temporary directory and atomic rename.
Profile and journal directories are root-owned with mode `0700`; their files use
`0600`.

Before another installation, `ready()` runs cleanup for an existing installer
transaction. Cleanup removes a staged profile only when its contents, hashes,
ownership, and modes match the journal. A changed profile is retained and
cleanup fails. An untracked profile is refused before slot writes rather than
reused as the next connection. These rules apply to both one-time and permanent
Developer Boot installation.

Before provisioning, check the active association and selected configuration.
For connection failures, inspect the staged profile's presence and permissions,
the `k2-dev-wifi` service, and normal network startup. For cleanup failures, check the journal
and file metadata before removing anything. Keep credentials and raw profiles
out of issue reports. The [installer tests](../../platform/tests/test_installer.py)
cover publication ordering, cleanup, and refusal of untracked state.
