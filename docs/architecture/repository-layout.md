# Repository layout

Use this map to locate code in the Platform repository. Firmware distribution
assembly is maintained in the main K2 Unlocked repository.

| Directory | Responsibility |
| --- | --- |
| `kernel/` | Source patches, board device trees, kernel configuration, builder, and host tests. |
| `platform/` | Layered rootfs builders, the K2 Unlocked A/B firmware installer and slot switcher, slot packing, and local Developer Boot packaging. |
| `compatibility-check/` | Compatibility Check bundle setup for printers running stock Creality firmware, diagnostic runtime, artifact tools, and tests. |
| `shared/` | Helpers used across build areas. |
| `tests/` | One entry point for the component test suites. |
| `docs/` | User guides, references, and development procedures. |

Each build area has an ignored `artifacts/` directory for reusable local
outputs. Keep temporary work under `work/` and private printer inputs outside
Git. Read [Platform development](../development/README.md) for build commands.
