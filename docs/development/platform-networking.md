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

## Inspect a running system

Run these commands from a shell on the installed system. Substitute the
interface and DNS name for the network you are checking.

| Check | Command | Expected result |
| --- | --- | --- |
| Storage and networking | `rc-service k2-storage status` and `rc-service networking status` | Both services report started. |
| Wi-Fi association | `iw dev wlan0 link` | The interface is associated with the intended access point. |
| Address and route | `ip -br address` and `ip route` | The selected interface has an address and a default route when the network provides one. |
| DNS | `nslookup example.org` | The configured resolver returns an answer. |
| Time | `rc-service chronyd status` and `chronyc tracking` | Chrony is running. Once synchronized, its tracking output identifies a usable reference. |
