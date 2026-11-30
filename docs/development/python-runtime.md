# Python runtime and component compatibility

The normal platform uses the standard, GIL-enabled CPython package pinned in
`rootfs/profiles/system/alpine.lock.json`. Prefer the newest maintained Python
line supplied by the selected Alpine stable feed that can be qualified with the
application stack. Do not mix edge repositories into a stable image to obtain a
newer interpreter.

The base manifest records the Python version, native ABI and pointer width.
The ARM build probe checks ZIP compression, SQLite, threads, default TLS
certificate validation, timezone data and loading of the locked native libraries.
Component qualification also requires testing the actual application artifacts.

## Application build contract

Component repositories declare their dependencies. Platform builds the isolated
Python environments and installs their dependency closure. Main K2 Unlocked
selects application releases, supplies configuration and enables the applicable
services during assembly. Printer profiles and macros belong in the configuration
repository.

The application contract uses separate environments under
`/usr/lib/k2-unlocked/venvs/klipper` and `/usr/lib/k2-unlocked/venvs/moonraker`.
Both environments use the APK-provided modules and install their own locked
wheel versions locally. Cartographer runs inside Klipper's environment. The
touchscreen backend uses `/usr/bin/python3`.

Native wheels and compiled Klipper helpers must match CPython, ARMv7 and musl.
Prepare both before image assembly. The build environment holds pip and the
development toolchain. The printer runs prebuilt artifacts.

Platform owns OpenRC service definitions, operating-system permissions and any
restricted helper for service status and permitted start, stop and restart
actions. Moonraker owns the backend that invokes that helper and reports results
through its API. For disposable prerequisite checks, set `[machine]` to
`provider: none` and leave application service control disabled.

| Component | Runtime contract |
| --- | --- |
| Klipper | greenlet/CFFI and native helper loading; macro/Jinja behavior; selected webhooks serializer. |
| Moonraker | Its declared Python/dependency range, native extensions and selected service provider. |
| Cartographer | Matching private plugin wheel, NumPy, typing extensions and selected SciPy features. Qualify native CDC ACM for the Alpine image. |
| Touchscreen | Standard-library Python, timezone data, framebuffer and input devices. |
| Camera | V4L2 device support, the selected crypto backend and FFmpeg for JPEG snapshots. |
| Creality Bridge | CA certificates for outbound TLS. The ARMv7 Go build has CGO disabled. |
| Fluidd and Mainsail | nginx for static assets and HTTP and WebSocket proxying. Node and package managers stay on the build host. |

Use each component's pinned dependencies and tests. A declared minimum Python
version, a successful dependency resolution or the presence of a wheel alone
does not prove compatibility. Interpreter upgrades require component rebuilding
and qualification, including any needed dependency updates in their owning
repositories. Fluidd/Mainsail static sites and native camera/bridge binaries do
not impose a Python runtime version.

## Stock compatibility tool and build host

The kernel compatibility installer starts on the user's existing firmware. It
must work with the supported stock Python and standard library without upgrading
them. That requirement does not constrain the normal Unlocked interpreter.
Use `tools/kernel-test/host/check-stock-python.py` with checksum-verified official
firmware inputs to validate the installer separately. Keep downloaded firmware
and extracted inputs outside Git.

Host build scripts have their own documented Python requirements. Host Python,
stock Python and the target application interpreter are separate environments;
record which one a test actually exercised.
