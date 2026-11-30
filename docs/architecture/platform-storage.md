# Platform storage handoff

The distribution owns persistent filesystem activation, compatible state
selection, migration and rollback. Platform startup consumes only a validated
handoff. It does not choose partition numbers, mount a stock overlay or discover
and initialize arbitrary writable storage.

All paths below are **printer filesystem paths**. The agreed permanent
namespace is `/mnt/UDISK/k2-unlocked/`. Platform settings use its `config/platform`,
`state/platform` and `secrets/platform` subdirectories. Application state and
configuration remain outside those platform subdirectories.

## Runtime interface

The distribution must bind the selected platform directories separately into:

| Runtime mount | Contents |
| --- | --- |
| `/run/k2-platform/storage/config` | `hostname`: one lowercase DNS label followed by a newline. |
| `/run/k2-platform/storage/state` | `schema`: `1` followed by a newline. |
| `/run/k2-platform/storage/secrets` | `root-password.sha512`: one salted SHA-512 crypt hash followed by a newline. |

The handoff directory and all three mount roots must belong to root with mode
`0700`. Required files must be root-owned regular files with mode `0600` and
one hard link. Symlinks are rejected. Each runtime location must have exactly
one visible mount entry and a writable ext4 mount and superblock. Ext4 is the
initial supported persistent filesystem; RAM-backed and overlay mounts do not
satisfy this interface.

`/usr/libexec/k2-platform/state-check` validates that interface without mounting
filesystems or writing persistent data. It runs only as root in a system-profile
image. Success prints `platform-storage-checked`; failure returns nonzero with
no settings or secret values in the error message.

## Activation responsibilities

The checker cannot establish that a mount came from the intended permanent
namespace, belongs to this printer or contains a rollback-compatible snapshot.
The distribution must validate those properties before exposing the handoff.
It must also preserve factory identity, calibration, Creality account data,
stock overlay boundaries and the confirmed firmware/state pair.

A successful check is a prerequisite for consuming persistent settings. It is
not permission to install firmware, promote a boot slot or migrate state.
The physical backing mount, activation ordering and recovery transaction need
separate distribution qualification. Generic platform images do not provide an
automatic storage activation hook.

In a distribution image, `/usr/libexec/k2-platform/storage-activate` is the
activation entry point. The OpenRC `k2-storage` service invokes it after local mount setup, then
requires its success and validates the handoff before dependent network and SSH
services start. The selected mounts must remain stable while any consumer is active.
See the [service guide](../development/platform-services.md) for lifecycle bounds.

Build-host seeds are described in the [base-system guide](../development/base-system.md).
They are private input trees, not active printer storage. Their local file
ownership must not be mistaken for the root ownership required by this runtime
interface. SSH host keys belong to the selected per-printer secrets directory
and must survive ordinary image replacement; they never belong in generic
rootfs artifacts.
