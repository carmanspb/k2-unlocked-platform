# Base Linux system

This guide explains how the normal operating-system profile fits into firmware assembly.
It uses Alpine ARMv7, apk and OpenRC with a separately built K2 kernel. Start with the
[Alpine build guide](alpine-base.md) to produce the base rootfs.

The [Buildroot kernel-test profile](minimal-linux.md) is a different userspace: it
deliberately limits services and returns from a diagnostic trial. Its init and
timed-return behaviour are not the normal system startup sequence.

## Responsibilities

The platform supplies Linux, device and module setup, networking, time, logging,
Dropbear and administration tools. Use distribution packages for those services.
The shared [Python runtime](python-runtime.md) comes from the pinned Alpine
package set. Platform builds the dependency environments from the component manifests.
Root is the only interactive administrator. The base retains Alpine's non-login
service identities and provisions the application accounts. Distribution assembly
sets service permissions defined in the [service account contract](platform-services.md#application-accounts-and-permissions).

Main K2 Unlocked chooses application versions, supplies application configuration, selects Platform-owned OpenRC services,
and assembles complete firmware. It also owns storage
activation, migrations, firmware/state selection and OTA/recovery transactions.
Moonraker's update manager does not manage distribution components.

## Private provisioning

Generic builds have locked passwords and no printer-specific keys or Wi-Fi settings.
Prepare the initial platform settings outside Git. Put the chosen root password in an
owned `0600` UTF-8 file, then run:

```sh
python3 platform/assemble/prepare-system-state.py \
  --password-file "${PRIVATE_BUILD_DIR:?}/root-password" \
  --output "${PRIVATE_BUILD_DIR:?}/platform-state"
```

The new private seed contains a hostname, schema and salted password hash, not the
plaintext password or SSH host keys. It never merges over existing settings. Its
manifest and password hash are private too. An optional explicit stock baseline import
can preserve the observed Ethernet MAC; see [networking](platform-networking.md).

The distribution must validate and expose the selected [storage
handoff](../architecture/platform-storage.md) before services consume these settings.
First provisioned startup generates a missing per-printer SSH host key; image updates
reuse it. A settings seed is an input to deployment, not an installer or a state
migration.

## Boot and qualification

[OpenRC services](platform-services.md) manage normal startup and shutdown. No stock
startup script or arbitrary shared writable directory is imported. The platform does not
select partition numbers or change the default boot selection.

Alpine userspace emulation uses the host kernel. A generic ARM VM can qualify startup
and service contracts but cannot establish K2 hardware support. Keep those checks
separate from printer acceptance, including Wi-Fi firmware/driver compatibility, device
identity, persistent-storage isolation and recovery.
