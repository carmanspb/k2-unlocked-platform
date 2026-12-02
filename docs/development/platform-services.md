# Platform services

Use this reference when integrating an application into the firmware. The
Alpine builder registers Platform services with OpenRC. Firmware assembly
selects the application services it needs.

## Boot services

`k2-storage` prepares runtime storage. `k2-startup-checker` depends on it
and provisions the selected printer's settings. Application services that
consume those settings must wait for provisioning. `k2-ssh` depends on
storage and networking. See the [storage handoff](../architecture/platform-storage.md).

## Application accounts and permissions

Root handles system administration. Platform supplies separate non-login
accounts for Klipper, Moonraker, touchscreen, camera, and Creality Bridge.
System packages retain their own identities, including nginx. Use only the
shared group access required for project files and sockets. Static web
files and Cartographer's Klipper integration use their existing service
context.

## SSH identity

Dropbear uses the root password and a per-device host key prepared at
startup. The base includes a default password hash for first-boot
provisioning. The printer keeps its own password state and host key in the
private storage handoff. Verify the host key before and after a firmware
change.
