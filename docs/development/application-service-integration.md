# Application service integration

K2 Unlocked Config maintains the [application configuration defaults](https://github.com/carmanspb/k2-unlocked-config/tree/main/printer)
under `printer/` and the [application OpenRC definitions](https://github.com/carmanspb/k2-unlocked-config/tree/main/services/init.d)
under `services/init.d/`. The [services directory](https://github.com/carmanspb/k2-unlocked-config/tree/main/services)
also contains the nginx, Fluidd, and Mainsail configuration.

Firmware assembly selects application packages, installs the matching defaults
and OpenRC definitions, and enables the services required by the image. If an
application reads settings at startup, its OpenRC definition must wait for
successful settings provisioning. Use the [Platform Services overview](https://github.com/carmanspb/k2-unlocked-platform-services/blob/main/docs/services-overview.md)
for the intended dependency and the assembled image's OpenRC definitions
when validating an existing build.

## Application accounts and permissions

Root handles system administration. Platform supplies separate non-login
accounts for Klipper, Moonraker, touchscreen, camera, and Creality Bridge.
System packages retain their own identities, including nginx. At image build,
all five application accounts join `k2-config` to access printer settings.
Moonraker joins `klipper` for the Klipper socket and shared G-code access.
Klipper joins `dialout` for the serial bus. Camera and touchscreen join
`video`, and touchscreen also joins `input`. The config directory belongs to Moonraker and
`k2-config` with mode `2770`. Moonraker owns its database directory with
mode `0700`. nginx serves the static web files, and the Cartographer plugin
runs in Klipper's service context.

See the [firmware assembly layout](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/firmware-assembly-layout.md) for installed paths and
[folder permissions](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/folder-permissions.md) for ownership and modes.
