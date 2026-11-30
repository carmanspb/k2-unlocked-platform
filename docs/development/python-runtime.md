# Python runtime and component compatibility

The normal platform uses the standard, GIL-enabled CPython package pinned in
`rootfs/profiles/system/alpine.lock.json`. Prefer the newest maintained Python
line supplied by the selected Alpine stable feed that can be qualified with the
application stack. Do not mix edge repositories into a stable image to obtain a
newer interpreter.

The base manifest records the Python version, native ABI and pointer width.
Its ARM build probe checks ZIP compression, SQLite, threads and default TLS
certificate validation. It does not establish application compatibility.

## Application build contract

Main K2 Unlocked selects component releases and their isolated environments.
Native wheels and compiled Klipper helpers must match the platform's CPython
ABI, ARMv7 architecture and musl runtime. Build those artifacts before image
assembly; do not compile them or run upstream application installers on the
printer. The base image includes neither pip nor development compilers.

| Component | Required qualification |
| --- | --- |
| Klipper | greenlet/CFFI and native helper loading; macro/Jinja behavior; selected webhooks serializer. |
| Moonraker | Its declared Python/dependency range, native extensions and selected service provider. |
| Cartographer | Plugin integration and selected NumPy/SciPy features. |
| Touchscreen | Backend imports, policy tests and API behavior. Its C display binary is a separate artifact. |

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
