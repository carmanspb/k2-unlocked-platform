# Platform services

Use this reference when integrating an application into the firmware. The
Platform builder registers Platform services with OpenRC. Firmware assembly
selects the application services it needs.

## Boot services

| Service | OpenRC dependency and role |
| --- | --- |
| `k2-storage` | Requires `localmount`. Validates the assembly-supplied storage handoff and prepares runtime configuration. |
| `networking` | Requires `k2-storage`. Reads `/run/k2-unlocked/interfaces`. |
| `k2-startup-checker` | Requires `k2-storage` and provides `k2-provision`. Application services that read provisioned settings declare `need k2-provision`. |
| `k2-ssh` | Requires `k2-storage` and the OpenRC `net` dependency. It can start independently of application provisioning. |
| `chronyd` | Requires `k2-storage` and reads `/run/k2-unlocked/chrony.conf`. |

See the [storage handoff](../architecture/platform-storage.md#storage-handoff).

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

## SSH identity

Dropbear uses the root password and a per-device host key prepared at
startup. The base includes a default password hash for first-boot
provisioning. The printer keeps its own password state and host key in the
private storage handoff. Verify the host key before and after a firmware
change.
