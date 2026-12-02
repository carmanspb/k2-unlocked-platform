# Configure Platform networking and time

Use this guide when assembling or inspecting network configuration for an
installed Platform system. The base image starts with loopback configuration.
Device-specific network inputs belong to provisioning.

## Verify networking

1. Confirm the storage handoff before starting services that use generated
   configuration.
2. Inspect the deployed interfaces and routing. On the printer, confirm the
   intended wireless or Ethernet interface is present and that the selected
   network can provide an address and route.
3. Confirm DHCP and DNS using the connection selected for the printer.
   Keep credentials and full identity details out of shared logs.
4. Check `chronyd` after networking is available. Platform reads its generated
   configuration from `/run/k2-unlocked/chrony.conf`.

The wireless service uses `/run/k2-unlocked/wpa_supplicant.conf`.
Keep personal wireless profiles out of generic artifacts. See the
[storage handoff](../architecture/platform-storage.md).
