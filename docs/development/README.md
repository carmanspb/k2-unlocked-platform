# Platform development

Use these guides to build Platform artifacts or validate a change. Run host
commands from the repository root unless the guide specifies another location.
For a first checkout, follow [Start developing Platform](getting-started.md).

## Architecture references

- [Firmware boot lifecycle and recovery](../architecture/boot-lifecycle.md)
- [Platform storage integration](../architecture/platform-storage.md)
- [Firmware assembly contract](../architecture/firmware-assembly.md)
- [Boot confirmation](../architecture/boot-confirmation.md)

## Build and release

- [Build the shared kernel](kernel-build.md)
- [Build the Platform filesystem](alpine-base.md)
- [Package the K2 kernel compatibility check](compatibility-build.md)
- [Choose versions and prepare a release](platform-versioning.md)

## Validate a build

- [Plan and assess hardware validation](kernel-validation.md)
- [Validate boot-image layout](boot-layout-validation.md)
- [Diagnose a leftover one-time boot request](developer-boot-recovery.md)
- [Run the host regression suite](../../tests/README.md)

## Integrate the base system

- [K2 Unlocked Platform responsibilities and artifacts](../platform/README.md)
- [Platform services](platform-services.md) and [application service integration](application-service-integration.md)
- [Networking and time](platform-networking.md)
- [Python runtime](python-runtime.md)
- [Repository protection](repository-protection.md)
