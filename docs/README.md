# Platform documentation

## Development policies

- [Contributing](../CONTRIBUTING.md)
- [Shared reporting guide](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/bug-reports.md)
- [Shared PR policy](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/pull-requests.md)
- [Shared privacy policy](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/documentation-privacy.md)
- [Repository protection setup](development/repository-protection.md)

## Architecture

- [Repository layout and source ownership](architecture/repository-layout.md)
- [Platform persistent-storage handoff](architecture/platform-storage.md)
- [Build version identity](architecture/build-versioning.md)
- [Boot-image memory layout](architecture/boot-layout.md)
- [Reserved-slot log format](architecture/slot-log.md)

## Development guides

- [Kernel builds and source pins](development/kernel-build.md)
- [Choosing versions and preparing releases](development/platform-versioning.md)
- [Minimal Linux root filesystem](development/minimal-linux.md)
- [Base Linux system](development/base-system.md)
- [Alpine base build](development/alpine-base.md)
- [Python runtime and component compatibility](development/python-runtime.md)
- [Platform service control and SSH](development/platform-services.md)
- [Platform networking and time](development/platform-networking.md)
- [Kernel, model-specific qualification and hardware validation](development/kernel-validation.md)
- [Boot-layout validation](development/boot-layout-validation.md)
- [Slot-log preparation and validation](development/slot-log-validation.md)
- [Diagnostic images](development/diagnostic-image.md)
- [Stock-kernel diagnostic control](development/stock-diagnostics.md)
- [Display, touch and camera checks](development/peripheral-diagnostics.md)
- [Wireless diagnostics](development/wireless-diagnostics.md)
- [Static diagnostic runtime](development/lean-diagnostic-runtime.md)
- [Watchdog and restart validation](development/watchdog-restart.md)
- [Kernel-test setup and workflow contract](../tools/kernel-test/README.md)

## Recovery

- [Recovering from a kernel compatibility check](recovery/kernel-test.md)
