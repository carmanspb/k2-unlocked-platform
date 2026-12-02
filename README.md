# K2 Unlocked platform

Platform sources and build tooling for K2 Unlocked. The Linux 6.18.66 kernel
build targets **K2 Plus and K2 Pro**, using shared kernel sources and separate
model-specific device trees. The guarded kernel/rootfs trial supports only
the qualified A-default K2 Plus layout. Base K2 hardware is not covered.

Start with [Contributing](CONTRIBUTING.md) and the [documentation index](docs/README.md).

See the [repository layout](docs/architecture/repository-layout.md) for source
ownership, installed printer files, host scripts and verification tooling.

See the [kernel build guide](docs/development/kernel-build.md) for source pins, model selection, artifacts and validation requirements.

For the stock-firmware trial entry point, start with the
[kernel compatibility workflow](compatibility-check/README.md). The
[diagnostic image guide](docs/development/diagnostic-image.md) describes the
separate low-level initramfs profile.

Validate the logging method first with the [stock-kernel diagnostic control](docs/development/stock-diagnostics.md).

Use the [kernel validation procedure](docs/development/kernel-validation.md) for preflight requirements, acceptance criteria and evidence boundaries.

The opt-in [peripheral diagnostic batch](docs/development/peripheral-diagnostics.md)
provides camera checks and an explicit display/physical-touch sequence.
Background checks preserve the loading screen. Ethernet inventory needs no
cable or peer; packet transfers use a separate developer check. Keep network
inputs and recovery backups private and outside report archives.

## Acknowledgments

Thanks to [Jacob10383](https://github.com/Jacob10383/k2-plus-custom-firmware) for his K2 firmware work and contributions to the community.
