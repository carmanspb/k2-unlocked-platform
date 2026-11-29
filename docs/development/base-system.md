# Base Linux system

The `system` profile builds the reusable OS foundation. The main K2 Unlocked
distribution selects application releases, installs their configuration and
service definitions, and assembles complete firmware. Kernel compatibility
checks use the separate `kernel-test` profile and its guarded trial workflow.

## Build

Use the host dependencies and pinned source archive from the
[minimal Linux build guide](minimal-linux.md#build). From the repository root:

```sh
python3 scripts/build/build-rootfs.py --profile system \
  --archive work/downloads/buildroot-2025.02.20.tar.xz \
  --output work/rootfs-system --jobs 4
```

Keep a separate output directory for each profile. `--reuse` refuses a target
built for a different profile, even if both use the same toolchain. Package
selection changes require a fresh target tree; downloading the same pinned
sources again is unnecessary because the download cache is shared.

The exported TAR, SquashFS, resolved Buildroot configuration and manifest are
under `artifacts/`. The manifest identifies this userspace as `k2-base-system`
and records `build_profile: system`. Diagnostic assembly requires
`k2-minimal-ssh` and rejects it. Neither userspace artifact is an installation
package or evidence of printer compatibility.

## Contents and startup

The system profile supplies BusyBox init, device discovery, module tools,
loopback setup and RAM-backed runtime mounts. Its root filesystem stays
read-only. It starts neither stock startup scripts nor printer applications.
It has no diagnostic return timer, slot-log writer or trial boot selection.

Tools include nano, BusyBox less and unzip, Info-ZIP zip, curl, OpenSSL,
network/process/storage inspection commands and SHA-256 checksums. The CA
bundle supports HTTPS verification. BusyBox wget uses OpenSSL verification;
its internal TLS fallback is disabled. Correct system time is required for
certificate validity checks.

Generic images contain a locked root account and no usable passwords, private
SSH keys or device-specific network configuration. Dropbear is built for root
password authentication, with public-key authentication and multi-user SSH
disabled. Packaged service identities remain available to applications; this
does not give them interactive SSH access. SSH must remain closed until
private authentication and persistent host-key storage are provisioned.

Normal init starts bounded RAM logging. Qualified distribution storage
activation can then enable SSH with persistent per-printer host keys and root
settings. Packaged rcS units are removed; the platform's explicit init and
[service control](platform-services.md) provide the OS lifecycle.

To prepare a private settings seed on the build host, put the chosen root
password in an owned `0600` UTF-8 file outside Git, then run:

```sh
python3 scripts/assemble/prepare-system-state.py \
  --password-file "${PRIVATE_BUILD_DIR:?}/root-password" \
  --output "${PRIVATE_BUILD_DIR:?}/platform-state"
```

The output is a new private tree containing `config/platform/hostname`,
`state/platform/schema` and `secrets/platform/root-password.sha512`. It includes
neither the plaintext password nor SSH host keys. Its manifest and password
hash are private too. The command refuses existing output; do not use it to
replace an active settings tree. It does not provision a generic rootfs or
activate printer storage. Keep the same per-printer host keys across OS updates
rather than generating keys during each image build.

## Storage and distribution integration

All paths in this section are **printer filesystem paths**. Factory partition
geometry and stock identity, calibration, account files and writable overlay
remain outside the platform's automatic startup. The distribution owns
activation of the dedicated `/mnt/UDISK/k2-unlocked/` data tree, compatible
state selection, migrations and rollback. A/B root selection does not isolate
shared writable storage.

Platform configuration, service state and secrets belong in platform-owned
subdirectories of that tree's `config/`, `state/` and `secrets/` directories.
The storage binding and activation interface must be qualified before adding
persistent writes or enabling remote access. Do not infer a mount target from
partition numbers, import a stock overlay or initialize an arbitrary shared
directory. Keep credentials and imported radio firmware outside generic images
and release artifacts.

The platform-side [storage handoff contract](../architecture/platform-storage.md)
defines the runtime mounts and read-only validator. Distribution activation and
physical backing storage still require their own qualification.

Full OS installation, component selection, application configuration, overall
service composition and OTA packaging belong to the main distribution. The
platform builder does not stage partitions or change boot selection.

## Offline verification

```sh
python3 -m unittest tests.rootfs.test_rootfs tests.rootfs.test_system_state tests.rootfs.test_system_storage -v
python3 -m unittest discover -s tests -v
```

The builder checks the resolved package/app-let configuration and actual TAR
contents before publishing its manifest. Profile checks reject mixed startup
payloads, private SSH provisioning and usable account passwords. Inspect the
resolved configuration and compare independently built artifact hashes before
claiming reproducibility. Host checks do not establish physical device support
or a recovery guarantee.
