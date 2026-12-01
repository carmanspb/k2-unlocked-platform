# Python runtime and component compatibility

Use this guide when selecting Python packages, building native extensions or upgrading
the target interpreter. The build host, the stock-firmware installer and the normal
Unlocked system are three different Python environments.

The normal system uses the GIL-enabled CPython package pinned in
`rootfs/profiles/system/alpine.lock.json`. A maintained Python line from the selected
Alpine stable feed keeps the interpreter and system libraries on one package base.
Mixing edge packages into that base creates a different runtime that needs its own
dependency and compatibility work.

The base manifest records the Python version, native ABI and pointer width. Its ARM
probe checks ZIP compression, SQLite, threads and default TLS certificate validation.
Application-level behaviour is checked separately below.

## Application build contract

Main K2 Unlocked selects the component releases to compose. Their dependency manifests
describe what Platform needs to preinstall in the runtime environments. Native wheels
and Klipper helpers are built for the target CPython ABI, ARMv7 and musl, then tested
before image assembly. Compilers and pip are build-time tools; application startup on
the printer should not need either of them.

| Component | Required qualification |
| --- | --- |
| Klipper | greenlet/CFFI and native helper loading; macro/Jinja behavior; selected webhooks serializer. |
| Moonraker | Its declared Python/dependency range, native extensions and selected service provider. |
| Cartographer | Plugin integration and selected NumPy/SciPy features. |
| Touchscreen | Backend imports, policy tests and API behavior. Its C display binary is a separate artifact. |

Use each component's pinned dependencies and tests. A declared minimum Python version, a
successful dependency resolution or the presence of a wheel alone does not prove
compatibility. Interpreter upgrades require component rebuilding and qualification,
including any needed dependency updates in their owning repositories. Fluidd/Mainsail
static sites and native camera/bridge binaries do not impose a Python runtime version.

## Stock compatibility tool and build host

The kernel compatibility installer starts on the user's existing firmware. It must work
with the supported stock Python and standard library without upgrading them. That
requirement does not constrain the normal Unlocked interpreter. Use
`tools/kernel-test/host/check-stock-python.py` with checksum-verified official firmware
inputs to validate the installer separately. Keep downloaded firmware and extracted
inputs outside Git.

Host build scripts have their own documented Python requirements. Host Python, stock
Python and the target application interpreter are separate environments; record which
one a test actually exercised.
