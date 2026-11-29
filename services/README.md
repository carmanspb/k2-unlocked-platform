# Platform services

`platform/k2-service` owns lifecycle control and command definitions for platform
OS daemons. `platform/ssh-prepare` validates the storage handoff and prepares
root SSH credentials, persistent host keys and the root home binding.

The system-profile build hook installs these sources as `/usr/sbin/k2-service`
and `/usr/libexec/k2-platform/ssh-prepare`. These are **printer filesystem paths**.
Keep one editable source here; profile overlays contain startup wiring, not
copies of service implementations. The kernel-test profile installs neither.

Application components supply their own service requirements. The main K2
Unlocked distribution owns application service composition, integration and
permissions for invoking privileged platform commands. Platform services do not
start Klipper, Moonraker, web interfaces or the touchscreen application.

See the [service guide](../docs/development/platform-services.md) and
[storage handoff contract](../docs/architecture/platform-storage.md).
