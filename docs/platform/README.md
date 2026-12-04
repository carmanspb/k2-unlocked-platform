# K2 Unlocked Platform

K2 Unlocked Platform builds the custom base filesystem that runs on top of
the [K2 kernel](../kernel/README.md). It assembles an ARMv7 musl userspace
from Alpine Linux 3.24.4.

## What Platform adds on top of the kernel

| Area | What the base includes |
| --- | --- |
| System startup | OpenRC, BusyBox, apk, and K2 services for storage setup, first-boot provisioning, and the boot splash. |
| Storage and logging | Filesystem and mount tools, RAM-backed temporary files and bounded system logs, and helpers for preparing persistent printer data. |
| Networking and time | Ethernet and Wi-Fi configuration, DHCP tooling, `wpa_supplicant`, wireless regulatory data, and Chrony time synchronization. |
| SSH and permissions | Dropbear password login for root, per-printer host-key setup, and separate non-login accounts for Klipper, Moonraker, touchscreen, camera, and Creality Bridge. |
| Device and admin tools | `mdev`, USB enumeration, module tools, process and network diagnostics, and `/usr/bin/taskset` for CPU affinity. |
| Application dependencies | Python 3.14, separate prebuilt Klipper and Moonraker environments, native libraries such as OpenBLAS and libsodium, and FFmpeg for camera and media processing. |
| Web serving | nginx and reserved destinations for the Fluidd and Mainsail static files. Firmware assembly supplies the sites and enables the web configuration it needs. |

The main K2 Unlocked repository combines the base with the matching kernel
and modules, application files, and printer configuration defaults.

## Build layers

| Layer | Input | Output under `platform/artifacts/<platform-version>/` |
| --- | --- | --- |
| Alpine | Locked Alpine APKs and ARM wheelhouse | `alpine/` with runtime packages and Python environments |
| Linux base | Alpine archive | `linux-base/` with OpenRC boot, basic networking, and Dropbear |
| Platform | Linux base archive | `platform/` with the K2 filesystem layout and services |
| Developer Boot | Platform archive and matching kernel | `developer-boot/` with a ZIP for staging one boot into the inactive slot |

The first three layers write a `rootfs.tar` and `manifest.json`. Firmware assembly
uses the archive from `platform/`. Developer Boot reuses its layout, storage,
SSH, and splash services. It creates missing persistent directories and links
without deploying application defaults. The trial ZIP leaves out the updater
and boot confirmation.

## Firmware assembly input

The [Alpine build guide](../development/alpine-base.md) produces these files in
`platform/artifacts/<platform-version>/platform/`.

| File | Contents and use |
| --- | --- |
| `rootfs.tar` | Base filesystem archive for firmware assembly. It contains the installed runtime packages, Python environments, accounts, and Platform services. Firmware assembly adds the kernel modules and application files before creating an installable image. |
| `manifest.json` | Archive SHA-256 and size, Alpine version and architecture, package inventory, Python runtime and dependency records, and input digests. Versioned builds also record the Platform version and source revision. |

Keep the archive and its manifest together. Before assembly, compare the
archive checksum with the `sha256` field in
`manifest.json` under `artifacts["rootfs.tar"]`. The separate
[firmware assembly contract](../architecture/firmware-assembly.md) explains
how these files are paired with the kernel and application artifacts.

## What runs on the printer

- [Platform storage integration](../architecture/platform-storage.md)
  maps image defaults, persistent printer data, and runtime files.
- [Platform services and startup dependencies](../development/platform-services.md)
  describes the storage, networking, SSH, and application dependencies.
- [Application service integration](../development/application-service-integration.md) covers OpenRC definitions and service accounts.
- [Networking and time](../development/platform-networking.md) covers the
  generated configuration and network checks.
- [Python runtime](../development/python-runtime.md) lists the installed
  environment paths and records how the wheelhouse is built.

To change the base, start with the
[system profile and dependency locks](../../platform/rootfs/profiles/system/)
and the [Alpine builder](../../platform/build/build-alpine.py). The
[developer quickstart](../development/getting-started.md) shows where this
build fits in the full workflow.
