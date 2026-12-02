# Platform repository layout

Use this map to find the source, build command or test responsible for a platform
change. Platform contains the kernel, base Linux userspace, hardware integration and
kernel compatibility tools. Component repositories contain application code and
requirements; the main K2 Unlocked project selects releases and assembles
installation/update images.

Build-host scripts and printer runtime files have different lifecycles. A file's
location in this repository does not imply that it runs on the printer.

## Source ownership

| Directory | Contents |
| --- | --- |
| `kernel/` | Kernel configurations, patches, device trees and board-support sources. Its builders live in `kernel/build/`. |
| `rootfs/configs/` | Restricted Buildroot package configuration. |
| `rootfs/profiles/` | Separate userspace profile configurations and overlays. |
| `rootfs/profiles/kernel-test/overlay/` | Restricted diagnostic startup, with paths relative to target `/`. |
| `rootfs/profiles/system/` | Alpine ARMv7 package lock and native storage checker. |
| `rootfs/hooks/` | Build-host cleanup and package configuration hooks. These are not printer commands. |
| `platform/build/` | Alpine base-rootfs and component dependency builders. |
| `shared/` | Build identity code used by the kernel and Platform builders. |
| `scripts/build/` | Compatibility paths for existing build callers during the layout migration. |
| `scripts/assemble/` | Platform image preparation and private provisioning inputs. These commands do not install images. |
| `scripts/validate/` | Platform configuration validation shared by builders and image preparation. |
| `services/` | OpenRC integration services, storage/SSH helpers and application-integration conventions. |
| `tools/kernel-test/host/` | Diagnostic builders, offline audits, VM checks and release-bundle preparation. |
| `tools/kernel-test/installer/` | Stock-compatible installer distributed with kernel-test releases. |
| `tools/kernel-test/runtime/` | Printer-side verification command, workflow/recovery modules and diagnostic payload sources. |
| `tests/` | Host regression suites grouped by kernel, rootfs and kernel-test responsibilities; shared native fixtures live in `tests/fixtures/`. |
| `docs/` | Developer guides, architecture references and recovery procedures. |
| `work/` | Ignored local build outputs and scratch files. Keep credentials and private printer data outside the checkout. |

## Installed paths and verification files

`rootfs/profiles/kernel-test/overlay/usr/sbin/k2-minimal-init` installs as
`/usr/sbin/k2-minimal-init` on the printer. It is not a build-host utility. Build hooks
under `rootfs/hooks/` run on the build host instead.

The minimal SSH profile is a restricted platform qualification image. Its init supports
guarded trials; it is not the finished distribution startup contract. Verification
payloads under `tools/kernel-test/runtime/diagnostic/` and `runtime/minimal-linux/` are
added by image preparation as needed, rather than treated as normal production
applications. Compatibility trials retain their storage, logging and recovery
restrictions.

## Entry points

Run commands from the repository root:

```sh
python3 kernel/build/build-kernel.py --help
python3 platform/build/build-alpine.py --help
python3 platform/build/build-rootfs.py --help
python3 scripts/assemble/prepare-minimal-rootfs.py --help
python3 scripts/assemble/prepare-minimal-boot.py --help
python3 tools/kernel-test/host/release-package.py --help
python3 -m unittest discover -s tests -v
```

Source organization is separate from the downloaded kernel-test bundle layout. Release
preparation keeps the bundle flat, so users still run `./kernel-test` after
installation. Installed bundles remain self-contained, including the files needed to
finish a pending trial and recovery. Previously prepared image manifests must be
regenerated and revalidated against their source paths.

See the [development index](../README.md), [base userspace
guide](../development/minimal-linux.md) and [kernel-test
workflow](../../tools/kernel-test/README.md).
