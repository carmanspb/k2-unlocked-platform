# Platform storage handoff

The selected firmware root contains Linux, the application binaries and the
prebuilt dependencies. K2 Unlocked reserves application directories under
`/usr/lib/k2-unlocked/` and web roots at `/var/www/fluidd` and
`/var/www/mainsail`. The base supplies its venvs, platform services,
`/etc/k2-unlocked/` metadata and `/usr/libexec/k2-unlocked/` helpers.
Distribution assembly adds application files, service definitions and web
routing. Root administers the system, including privileged setup. SSH provides
remote access to root. Application services use the [service account contract](../development/platform-services.md#application-accounts-and-permissions),
including resource-specific groups and Platform's restricted OpenRC interface.

## Shared partition

Distribution activation selects the approved writable ext4 UDISK and owns
migration and rollback. Its K2 Unlocked tree is `/mnt/UDISK/.k2-unlocked/`.
The existing Creality tree and all other user files stay in place.

| Path under `.k2-unlocked/` | Contents |
| --- | --- |
| `system/platform/` | Hostname, layout schema, network configuration, web selection and a mode-`0700` private directory for authentication files. |
| `system/camera/`, `system/creality-bridge/` | Component settings supplied during distribution assembly. |
| `printer_data/` | K2 Unlocked configuration and database. `gcodes` and `timelapse` link to the existing Creality directories under `/mnt/UDISK/printer_data/`. `logs` and `comms` link to `/var/log/k2-unlocked` and `/run/k2-unlocked`. |

Shared media links are created inside the private tree. Their
destinations remain in the existing Creality tree. Activation is responsible
for checking those destinations before applications can use them.

## Runtime mounts

The distribution supplies the root-owned `0755` hook
`/usr/libexec/k2-unlocked/storage-activate` and bind-mounts the selected
directories into `/run/k2-unlocked/storage/`.

| Mount | Backing path relative to the UDISK root |
| --- | --- |
| `platform` | `/.k2-unlocked/system/platform` |
| `private` | `/.k2-unlocked/system/platform/private` |

`state-check` requires one visible writable ext4 mount per path with the
expected mount root. The handoff and mount roots must be root-owned real
directories with mode `0700`. The checker requires a DNS label in
`platform/hostname`, `2` in `platform/schema`, and a salted SHA-512 crypt
hash in `private/root-password.sha512`. Each file ends in a newline and must
be a root-owned regular file with mode `0600` and one hard link.

The checker verifies the handoff read-only. Distribution activation remains
responsible for selecting and verifying the physical backing partition,
its identity, and compatible state. It must keep the mount roots stable
while services are active. SSH uses the slot's `/root` with links to the
application directories and `/mnt/UDISK/.k2-unlocked/printer_data`. Temporary
authentication files stay in `/run/k2-unlocked/ssh/`. Existing
`system/root-home/` contents remain on UDISK for recovery or rollback.

The generic base leaves activation to distribution assembly. The previous
non-hidden development layout uses a different schema. Prepare a fresh seed or
explicitly migrate compatible settings into the new tree during assembly.
Retain the old tree for rollback with its matching image. See the
[base build guide](../development/base-system.md) and
[service guide](../development/platform-services.md).

## Startup provisioning

After verifying and mounting UDISK, the distribution's activation hook calls
`provision-settings prepare-storage` before binding the platform and private
directories. First initialization seeds the default root password hash and
selects Fluidd. The independent SSH service completes machine-specific key
generation. Later boots reuse the saved settings and credentials.

For an assembled firmware, the packager writes `/etc/k2-unlocked/firmware-version`
and supplies `/etc/k2-unlocked/defaults/`. The activation hook supplies the
stock factory selectors in the protected `system/platform/factory-model`
file, as three whitespace-separated values in model, board, revision order.
Capture them from the stock printer's read-only factory selectors before
switching firmware. Provisioning cross-checks the running device tree and
currently recognizes the qualified K2 Plus combination only.

OpenRC runs `k2-provision` after `k2-storage`. Dependent applications wait
for it to succeed. It copies the selected profile and defaults on first
boot and preserves existing settings on a normal restart. A changed version
with live settings requires an updater handoff. Until that format is defined,
the service reports the mismatch and leaves the live settings in place.
