# Platform storage and startup provisioning

Use this reference to decide where files belong and how their lifecycle
changes on first boot and after a firmware update.

| Location | Contents and ownership |
| --- | --- |
| `/etc/k2-unlocked/defaults/` | Firmware assembly supplies model and application defaults in the image. |
| `/mnt/UDISK/.k2-unlocked/printer_data/config/` | Editable printer settings. Moonraker and approved application accounts share access through the configuration group. |
| `/mnt/UDISK/.k2-unlocked/printer_data/database/` | Private Moonraker database. |
| `/mnt/UDISK/.k2-unlocked/system/` | Persistent Platform state and private application state. |
| `/mnt/UDISK/.k2-unlocked/update/pending/` | Private updater staging. |
| `/mnt/UDISK/printer_data/` | Existing shared G-code and finished timelapses, reached through links. |
| `/var/www/fluidd/`, `/var/www/mainsail/` | Static web clients supplied at assembly. |
| `/run/k2-unlocked/`, `/var/log/k2-unlocked/` | Runtime state and logs recreated at startup. |

The persistent configuration includes the selected Klipper model file as
`printer.cfg`, shared Klipper includes, `moonraker.conf`, `native-screen.cfg`,
`camera.json`, and `creality-bridge.json`. The provisioner checks factory
identity against the running device tree before choosing the model file.
The [provisioner](../../platform/services/platform/provision-settings) lists
the exact supported factory identities, independently of kernel board support.

## Provisioning decisions

| Situation | Behavior |
| --- | --- |
| First boot | Creates the managed directories and links. Identical files are accepted on retry. Unexpected conflicts stop provisioning. |
| Same firmware version | Keeps existing settings and checks that managed files still exist. |
| New firmware version | Requires a matching private update handoff and trial marker before replacing managed defaults. The updater prepares the configuration backup. Provisioning checks the new bundle and archives conflicting settings before replacement. |
| Base filesystem alone | Prepares Platform storage without an application configuration bundle. |

The startup checker publishes `system.json` under `system/platform/` and
writes the applied version marker after provisioning succeeds. The persistent
`system/platform/web-current` selection defaults to Fluidd on initial setup.
Later boots keep a valid selection and expose it under
`/run/k2-unlocked/web/current`.

SSH uses a per-printer host key and private login state. The startup path
keeps existing credentials across firmware updates. Provisioning uses factory
identity for model detection and keeps K2 Unlocked's settings under its own
directory on UDISK.

See [service startup](service-startup.md) for when applications can access
these paths and [Platform services](../development/platform-services.md) for
account and SSH permissions.

The [provisioning tests](../../platform/tests/test_provision_settings.py)
cover first boot, repeated boots, and authenticated update handoffs.
