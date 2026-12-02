# Host verification tools

Run these commands on the development computer, from the repository root.

| Commands | Purpose |
| --- | --- |
| `build-diagnostic-userspace.py`, `build-iw.py`, `build-wpa.py` | Build pinned diagnostic userspace dependencies. |
| `prepare-diagnostic.py`, `prepare-stock-bootstrap.py` | Prepare diagnostic and stock-control artifacts. |
| `audit-*.py`, `check-emac-binding.py` | Inspect boot paths, compiled hardware code and bindings offline. Unicorn-based audits require the Python `unicorn` package. |
| `smoke-*.py` | Exercise image, log, startup and return paths in local emulation. QEMU checks need the documented emulator and cross-toolchain inputs. |
| `wireless-diagnostic.py`, `operator-diagnostic.py`, `operator-host.py` | Prepare private wireless inputs or support explicitly selected developer diagnostics. |
| `build-shared-trial-rootfs.py` | Assemble a read-only SquashFS with generic ARM BusyBox and modules from the shared kernel build. |
| `release-package.py` | Build the stock-compatible installer and bundle. Pass `--kernel` the shared build artifacts directory to include the exact versioned kernel image. Pass `--trial-rootfs` to include the matching SquashFS. |
| `check-stock-python.py` | Verify printer-side Python compatibility using an extracted official interpreter under emulation. |

Kernel and Alpine builders live in [`kernel/build/`](../../kernel/build/) and
[`platform/build/`](../../platform/build/). Printer-side code and payload sources live in
[`runtime/`](../runtime/). See the [workflow](../README.md) and
[development guides](../../docs/README.md) for required inputs and hardware
qualification boundaries.

In an installed shared-image bundle, `kernel-test --preflight` checks the
factory model and stock boot inputs without staging. It recognizes K2 Plus
(`F008`) and K2 Pro (`F012`). Pro requires the panel argument used by the
shared kernel selector. Inconsistent or unsupported inputs stop the check.

The locally built bundle supports read-only preflight. Enabling `--start` and
`--report` for distribution requires reviewed recovery and trial qualification
for both models, tied to the exact image and SquashFS SHA-256 values. The build
accepts that record with `--qualification` and its recovery guide with
`--recovery-url`. A qualified trial uses the default private directory on UDISK.
