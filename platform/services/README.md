# Platform services

Alpine's packaged OpenRC services manage devices, mounts, networking, time and
logging. Do not replace their standard lifecycle or DHCP logic with a platform
controller.

`openrc/k2-storage` validates the distribution-selected settings through
`platform/storage-prepare` and the native read-only storage checker.
`openrc/k2-ssh` starts packaged Dropbear after `platform/ssh-prepare` validates
credentials and prepares persistent host keys and root settings. These thin
integration services do not choose partitions or install firmware.

The Alpine builder installs the OpenRC sources under `/etc/init.d/` and helpers
under `/usr/libexec/k2-unlocked/`. Those are target filesystem paths. Keep one
editable service source here. The restricted kernel-test profile installs none
of these sources.

Main K2 Unlocked owns application service definitions and composition. Application
components own their lifecycle requirements, including safe feature enable/disable.
See the [service guide](../../docs/development/platform-services.md),
[networking guide](../../docs/development/platform-networking.md) and
[storage handoff](../../docs/architecture/platform-storage.md).
