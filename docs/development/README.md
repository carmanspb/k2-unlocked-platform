# Platform development

Use these guides to build Platform artifacts or validate a change. Run host
commands from the repository root unless the guide specifies another location.
For a first checkout, follow [Start developing Platform](getting-started.md).

## Architecture references

- [Firmware boot lifecycle and recovery](../architecture/boot-lifecycle.md)
- [Platform storage and startup provisioning](../architecture/platform-storage.md)
- [Firmware assembly contract](../architecture/firmware-assembly.md)
- [Service startup and boot confirmation](../architecture/service-startup.md)

## Build and release

- [Build the shared kernel](kernel-build.md)
- [Build the Alpine base filesystem](alpine-base.md)
- [Package the K2 kernel compatibility check](compatibility-build.md)
- [Choose versions and prepare a release](platform-versioning.md)

## Validate a build

- [Plan and assess hardware validation](kernel-validation.md)
- [Validate boot-image layout](boot-layout-validation.md)
- [Run the host regression suite](../../tests/README.md)

## Integrate the base system

- [K2 Unlocked Platform responsibilities and artifacts](../platform/README.md)
- [Service accounts and SSH](platform-services.md)
- [Networking and time](platform-networking.md)
- [Python runtime](python-runtime.md)
- [Repository protection](repository-protection.md)
