# Platform storage and startup

Use this reference to locate deployed settings and understand when a service
can consume them. Platform prepares runtime storage and provisions printer
settings before dependent services start.

| Location | Role |
| --- | --- |
| `/etc/k2-unlocked/` | Image defaults and provisioning inputs. |
| `/mnt/UDISK/.k2-unlocked/` | Printer-specific K2 Unlocked data. |
| `/run/k2-unlocked/` | Generated configuration and runtime state recreated at boot. |
| `/var/www/fluidd/`, `/var/www/mainsail/` | Packaged static web clients. |

## Startup order

`k2-storage` prepares the handoff. The OpenRC service `k2-startup-checker`
requires storage and starts provisioning. The provisioner checks the stock
model, board and revision against the running device tree before it chooses
printer configuration. Consult the
[provisioner](../../platform/services/platform/provision-settings) for its
supported identity tuples and required file ownership.

Provisioning uses the selected model's Klipper configuration and the image
defaults for Moonraker, camera, touchscreen, and Creality Bridge. It also
maintains the persistent web client selection. The updater's handoff is
required to replace settings on a qualified update. The base archive supplies
the startup service. Firmware assembly supplies the packaged defaults.

## Persistent identity

SSH startup prepares a device host key and uses the private root login
configuration through the runtime handoff. Keep credentials, factory
identity, and private provisioning outside Git. For access boundaries, see
[Platform services](../development/platform-services.md).
