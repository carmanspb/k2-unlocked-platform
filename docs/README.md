# Platform documentation

Printer owners can start with the user guides. Developers can use the
technical references to understand the system and the development guides to
build and verify it.

| Section | What you'll find |
| --- | --- |
| [Kernel features](features/kernel-features.md) | Kernel capabilities and their benefits. |
| [Alpine base system features](features/alpine-platform-features.md) | Included tools, networking, service management, and application support. |
| [Compatibility-check features](features/kernel-compatibility-check.md) | Test protections, hardware checks, reports, and limitations. |
| [Kernel](kernel/README.md) | Supported kernel targets, board selection, boot image, and module layout. |
| [K2 Unlocked Platform](platform/README.md) | Base filesystem, exported artifacts, and runtime responsibilities. |
| [K2 kernel compatibility check](compatibility-check/README.md) | Release contents, trial lifecycle, and result meanings. |
| [Compatibility check recovery](https://k2unlocked.org/kernel-compatibility.html#recovery) | What to do if stock firmware does not return. |
| [User guides](user-guide/README.md) | Run the check or recover after it. |
| [Architecture](development/README.md#architecture-references) | Boot lifecycle, storage, firmware assembly, and boot confirmation. |
| [Development](development/README.md) | Build, assemble, validate, and prepare releases. |

The [repository layout](architecture/repository-layout.md) explains where
sources and build artifacts live.

For Creality startup, one-time boot requests, and handler cleanup, see
[Creality K2 Boot lifecycle and K2 Unlocked boot management](architecture/boot-lifecycle.md).
For retained messages and their acceptance conditions, see
[Known boot warnings and rationale](kernel/boot-warnings.md).
