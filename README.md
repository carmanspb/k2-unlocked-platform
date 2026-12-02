# K2 Unlocked Platform

K2 Unlocked Platform provides the foundation for K2 Unlocked firmware. It
builds the shared Linux kernel and matching modules for K2 Plus and K2 Pro,
the custom base filesystem built from Alpine Linux 3.24.4, and the boot tools.
The base comes with system services, native libraries, and prebuilt Python
environments for Klipper and Moonraker.

Platform artifacts are inputs to firmware assembly. The main K2 Unlocked
repository adds the printer applications, web interfaces, application service
definitions, and printer configuration defaults to produce installable firmware.

See [what Platform includes](docs/platform/README.md#what-platform-adds-on-top-of-the-kernel)
for the base filesystem inventory.

If you own a printer, start with the [K2 kernel compatibility check guide](docs/user-guide/kernel-compatibility.md).
If you build or maintain Platform, start with the [developer quickstart](docs/development/getting-started.md)
or browse the [documentation index](docs/README.md).

## Acknowledgments

Thanks to [Jacob10383](https://github.com/Jacob10383/k2-plus-custom-firmware)
for his K2 firmware work and contributions to the community.
