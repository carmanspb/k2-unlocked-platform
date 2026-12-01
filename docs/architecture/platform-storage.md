# Platform storage handoff

The storage handoff connects a replaceable system image to the printer's persistent
settings. Platform services consume validated runtime mounts; the main distribution
chooses their backing directories and handles migrations, rollback and activation.

This reference describes the implemented runtime interface. Its `config`, `state` and
`secrets` roles do not require the same names in the permanent user-visible directory
layout. They are separate mounts so that startup can check each source and its
permissions before networking and SSH start.

All paths below are printer filesystem paths.

## Runtime interface

The activation hook exposes the selected persistent directories at these mounts:

| Runtime mount | Contents |
| --- | --- |
| `/run/k2-platform/storage/config` | `hostname`: one lowercase DNS label followed by a newline. |
| `/run/k2-platform/storage/state` | `schema`: `1` followed by a newline. |
| `/run/k2-platform/storage/secrets` | `root-password.sha512`: one salted SHA-512 crypt hash followed by a newline. |

The checker accepts root-owned handoff directories with mode `0700` and root-owned
regular input files with mode `0600` and one hard link. It rejects symlinks. Each
location has one visible mount entry, backed by a writable ext4 mount and superblock. A
RAM-backed or overlay mount therefore cannot stand in for persistent storage at this
interface.

`/usr/libexec/k2-platform/state-check` validates that interface without mounting
filesystems or writing persistent data. It runs only as root in a system-profile image.
Success prints `platform-storage-checked`; failure returns nonzero with no settings or
secret values in the error message.

## Activation responsibilities

The checker cannot establish that a mount came from the intended permanent namespace,
belongs to this printer or contains a rollback-compatible snapshot. The distribution
must validate those properties before exposing the handoff. It must also preserve
factory identity, calibration, Creality account data, stock overlay boundaries and the
confirmed firmware/state pair.

A successful check establishes that services can read the handoff. It does not verify an
installer, promote a boot slot or migrate data. Those operations belong to the
distribution's storage and recovery transaction. Generic platform images omit the
activation hook because they have no selected printer storage.

In a distribution image, `/usr/libexec/k2-platform/storage-activate` is the activation
entry point. The OpenRC `k2-storage` service invokes it after local mount setup, then
requires its success and validates the handoff before dependent network and SSH services
start. The selected mounts must remain stable while any consumer is active. See the
[service guide](../development/platform-services.md) for lifecycle bounds.

Build-host seeds are described in the [base-system
guide](../development/base-system.md). They are private input trees, not active printer
storage. Their local file ownership must not be mistaken for the root ownership required
by this runtime interface. SSH host keys belong to the selected per-printer secrets
directory and must survive ordinary image replacement; they never belong in generic
rootfs artifacts.
