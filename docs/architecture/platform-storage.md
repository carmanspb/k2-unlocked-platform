# Platform storage and startup provisioning

Use this reference to place firmware defaults, persistent printer data,
and files generated at startup.

| Location | Contents and ownership |
| --- | --- |
| `/etc/k2-unlocked/defaults/` | Firmware assembly supplies model and application defaults in the image. |
| `/mnt/UDISK/.k2-unlocked/printer_data/config/` | Editable printer settings. Moonraker and approved application accounts share access through the configuration group. |
| `/mnt/UDISK/.k2-unlocked/printer_data/database/` | Private Moonraker database. |
| `/mnt/UDISK/.k2-unlocked/system/` | Persistent Platform state and private application state. |
| `/mnt/UDISK/printer_data/` | Existing shared G-code and finished timelapses, reached through links. |
| `/var/www/fluidd/`, `/var/www/mainsail/` | Static web clients supplied at assembly. |
| `/mnt/UDISK/.k2-unlocked/printer_data/logs/` | Persistent application logs. Each service writes to its own directory, with shared log access for Moonraker. |
| `/run/k2-unlocked/`, `/var/log/` | RAM-backed runtime state and system logs recreated at startup. |

The persistent configuration includes the selected Klipper model file as
`printer.cfg`, shared Klipper includes, `moonraker.conf`, `native-screen.cfg`,
`camera.json`, and `creality-bridge.json`. The provisioner checks factory
identity against the running device tree before choosing the model file.
The [provisioner](../../platform/services/platform/provision-settings) lists
the exact supported factory identities, independently of kernel board support.

## Storage handoff

Firmware assembly supplies `/usr/libexec/k2-unlocked/storage-activate`.
At startup, `k2-storage` runs this root-owned helper and validates the
handoff under `/run/k2-unlocked/storage/`. The handoff supplies the selected
hostname, network configuration, and private SSH state. A missing helper
or invalid handoff stops `k2-storage`, so its networking and SSH dependents
cannot start.

The startup checker uses the verified UDISK mount and bundled defaults.
It creates the managed data directories and links for G-code, timelapses,
and logs. If a shared directory is missing, it creates the empty directory.
After validating the storage handoff, `k2-storage` prepares
`/mnt/UDISK/printer_data/gcodes` as `root:klipper` with mode `2775`.
Moonraker uses its `klipper` group membership to upload files. The setgid bit
makes newly created files inherit the group. Existing entries retain their
owners and modes.

Storage preparation also creates `/mnt/UDISK/.k2-unlocked/scratch/`. The
`nginx/` subtree is private to nginx and holds request bodies and upstream
temporary files. The `timelapse/` directory is private to Moonraker and holds
frames while a timelapse is being generated. The Platform configures nginx to
use these paths and start after storage preparation.

The Platform archive supplies `/root/printer_data`, which points
to the persistent printer data directory.

## Provisioning decisions

| Situation | Behavior |
| --- | --- |
| First boot | Creates the managed directories and links. Identical files are accepted on retry. Unexpected conflicts stop provisioning. |
| Same firmware version | Keeps existing settings and checks that managed files still exist. |

The startup checker publishes `system.json` under `system/platform/` and
writes the applied version marker after provisioning succeeds. The persistent
`system/platform/web-current` selection defaults to Fluidd on initial setup.
Later boots keep a valid selection and expose it under
`/run/k2-unlocked/web/current`.

The per-printer SSH host key and password state live under
`/mnt/UDISK/.k2-unlocked/system/platform/private/`. The storage handoff
exposes them under `/run/k2-unlocked/storage/private/` for Dropbear.
Provisioning uses factory identity for model detection and keeps K2
Unlocked's settings under its own directory on UDISK.

See [service startup](../development/platform-services.md#boot-services) for when applications can access
these paths and [Platform services](../development/platform-services.md) for
account and SSH permissions.

The [provisioning tests](../../platform/tests/test_provision_settings.py)
cover first boot and repeated boots.
