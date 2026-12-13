# K2 Unlocked Platform

K2 Unlocked Platform builds the custom base filesystem that runs on top of
the [K2 kernel](../kernel/README.md). It assembles an ARMv7 musl userspace
from Alpine Linux 3.25.0.

## What Platform adds on top of the kernel

| Area | What the base includes |
| --- | --- |
| System startup | OpenRC, BusyBox, apk, and Alpine startup services. |
| Storage and logging | Filesystem and mount tools, RAM-backed temporary files and bounded system logs, and boot-selection utilities. |
| Networking and time | Ethernet and Wi-Fi configuration, DHCP tooling, `wpa_supplicant`, wireless regulatory data, and Chrony time synchronization. |
| SSH and permissions | The Dropbear package and separate non-login accounts for Klipper, Moonraker, touchscreen, camera, and Creality Bridge. |
| Device and admin tools | `mdev`, USB enumeration, module tools, process and network diagnostics, and `/usr/bin/taskset` for CPU affinity. |
| Application dependencies | Python 3.14, separate prebuilt Klipper and Moonraker environments, native libraries such as OpenBLAS and libsodium, and FFmpeg for camera and media processing. |
| Web serving | nginx and reserved destinations for the Fluidd and Mainsail static files. Firmware assembly supplies the sites and enables the web configuration it needs. |

The main K2 Unlocked repository combines the base with the matching kernel
and modules, application files, and printer configuration defaults.

## Alpine packages on the printer

The firmware pins every shipped Alpine package to the version used when the
Platform image was built. `apk add <package>` remains available for extra
applications from the configured Alpine repositories. A normal `apk upgrade`
can update K2 feed packages and other user-installed packages, but cannot
replace the pinned Alpine base system.
Base system updates arrive through a new K2 Unlocked firmware image, where the
package set is built and verified together.

## Runtime log storage

Platform mounts `/var/log` on an 8 MiB RAM filesystem. BusyBox rotates
`/var/log/messages` and `/var/log/nginx-access.log` at 128 KiB each, retaining
two previous files per destination. nginx sends warnings and errors to the
system log and HTTP access records to the separate access log, so routine
web traffic cannot displace service diagnostics. Both logs are lost on reboot.

Klipper and Moonraker keep their own logs on persistent printer storage.

## Build layers

| Layer | Input | Output under `platform/artifacts/<platform-version>/` |
| --- | --- | --- |
| Alpine | Locked Alpine APKs and ARM wheelhouse | `alpine/` with runtime packages and Python environments |
| Linux base | Alpine archive | `linux-base/` with OpenRC boot, basic networking, and Dropbear |
| Platform | Linux base archive | `platform/` with board configuration and boot utilities |

Each layer writes a `rootfs.tar` and `manifest.json`. The K2 Unlocked
firmware assembler uses the archive from `platform/` and selects the
services needed for standard firmware.

## Local Developer Boot

[Build Developer Boot locally](../development/alpine-base.md#build-developer-boot)
when you need a printer trial. The local builder takes the Platform archive,
a matching kernel, and an ARMv7 Platform Services package. It adds the
developer services and writes an installable A/B trial ZIP in ext4 or SquashFS
format. Platform CI builds the reusable inputs. Developers build the trial
image on demand.

Developer Boot and standard firmware share the
[firmware ZIP contract and installer](../architecture/firmware-assembly.md#installer-handoff).
See the [Platform Services overview](https://github.com/carmanspb/k2-unlocked-platform-services/blob/main/docs/services-overview.md)
for service behavior and dependencies.

## Firmware assembly input

The [Alpine build guide](../development/alpine-base.md) produces these files in
`platform/artifacts/<platform-version>/platform/`.

| File | Contents and use |
| --- | --- |
| `rootfs.tar` | Base filesystem archive for firmware assembly. It contains the installed runtime packages, Python environments, and accounts. Firmware assembly adds the K2 services, kernel modules, and application files before creating an installable image. |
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
