# Host verification tools

Run these commands on the development computer, from the repository root.

| Commands | Purpose |
| --- | --- |
| `build-diagnostic-userspace.py`, `build-iw.py`, `build-wpa.py` | Build pinned diagnostic userspace dependencies. |
| `prepare-diagnostic.py`, `prepare-stock-bootstrap.py` | Prepare diagnostic and stock-control artifacts. |
| `audit-*.py`, `check-emac-binding.py` | Inspect boot paths, compiled hardware code and bindings offline. Unicorn-based audits require the Python `unicorn` package. |
| `smoke-*.py` | Exercise image, log, startup and return paths in local emulation. QEMU checks need the documented emulator and cross-toolchain inputs. |
| `wireless-diagnostic.py`, `operator-diagnostic.py`, `operator-host.py` | Prepare private wireless inputs or support explicitly selected developer diagnostics. |
| `release-package.py` | Build the stock-compatible installer and flat user bundle. |
| `check-stock-python.py` | Verify printer-side Python compatibility using an extracted official interpreter under emulation. |

Platform builders and shared image preparation live under
[`scripts/`](../../../scripts/). Printer-side code and payload sources live in
[`runtime/`](../runtime/). See the [workflow](../README.md) and
[development guides](../../../docs/README.md) for required inputs and hardware
qualification boundaries.
