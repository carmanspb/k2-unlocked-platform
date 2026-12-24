# Python runtime

Platform prebuilds the following Python environments when it builds the
firmware base. Both use Python 3.14 on Alpine Linux 3.25.1 ARMv7 with musl.

| Environment | Installed directory |
| --- | --- |
| Klipper | `/usr/lib/k2-unlocked/venvs/klipper/` |
| Moonraker | `/usr/lib/k2-unlocked/venvs/moonraker/` |

Component repositories declare their dependencies. Platform prepares both
environments from reviewed locks and checks their imports before export.
Source wheels build in a disposable target tree.

## Build and verify the environments

Follow the [Alpine build guide](alpine-base.md#prepare-the-wheelhouse)
for cache preparation and the normal emulated build. The wheelhouse
manifest records the input locks, builder digest, and hashes of the
selected wheels. The final builder checks this provenance before use.

The optional wheel builder flags `--cross-cc` and `--host-python` build
CFFI and streaming-form-data with an ARM hard-float musl compiler.
That path needs host Python 3.14 with pip and setuptools 78.1.1.
The standard emulated build uses the target Python and compiler.
