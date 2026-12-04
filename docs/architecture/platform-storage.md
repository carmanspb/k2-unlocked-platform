# Platform storage integration

The [firmware assembly layout](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/firmware-assembly-layout.md) defines installed paths.
The [folder permissions reference](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/folder-permissions.md) defines ownership and modes.
See the [Platform Services overview](https://github.com/carmanspb/k2-unlocked-platform-services/blob/main/docs/services-overview.md) for the intended directory
repair, settings provisioning, and persistent state behavior.

## Storage handoff

For images built with the storage activation handoff, firmware assembly
supplies the root-owned `/usr/libexec/k2-unlocked/storage-activate` helper.
Platform validates its handoff under `/run/k2-unlocked/storage/` before
using the supplied hostname, network configuration, or private SSH state.
See the [storage activation script](../../platform/services/openrc/k2-storage)
for the handoff checks used by these images.

Platform also configures nginx's writable request and upstream temporary
paths so it can run from a read-only root filesystem. See
[Application service integration](../development/application-service-integration.md)
for service accounts.
