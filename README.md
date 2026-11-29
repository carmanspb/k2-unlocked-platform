# K2 Unlocked platform

Platform sources and build tooling for K2 Unlocked. The experimental kernel build targets the **K2 Plus and K2 Pro**. Base K2 hardware is not covered.

Start with [Contributing](CONTRIBUTING.md) and the [documentation index](docs/README.md).

See the [repository layout](docs/architecture/repository-layout.md) for source
ownership, installed printer files, host scripts and verification tooling.

See the [kernel build guide](docs/development/kernel-build.md) for source pins, model selection, artifacts and validation requirements.

For the first custom-kernel trial, see the [diagnostic image guide](docs/development/diagnostic-image.md).

Validate the logging method first with the [stock-kernel diagnostic control](docs/development/stock-diagnostics.md).

Use the [kernel validation procedure](docs/development/kernel-validation.md) for preflight requirements, acceptance criteria and evidence boundaries.

For the stock-firmware user entry point and release-bundle setup, see [kernel compatibility check](tools/kernel-test/README.md). Low-level diagnostic assets live in [kernel-test runtime](tools/kernel-test/runtime/diagnostic/).

The opt-in [peripheral diagnostic batch](docs/development/peripheral-diagnostics.md) prepares stock-matched display, virtual input and UVC checks. Network recovery backups must be kept private and outside report archives.

## Acknowledgments

Thanks to [Jacob10383](https://github.com/Jacob10383/k2-plus-custom-firmware) for his K2 firmware work and contributions to the community.
