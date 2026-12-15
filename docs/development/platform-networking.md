# Configure Platform networking and time

Use this guide to inspect network and time configuration in Developer Boot
images built with the Platform Services package. Linux base starts with a
loopback interface. Developer Boot supplies a bundled Ethernet profile and
prepares `/run/k2-unlocked/interfaces` for Alpine networking. A staged Wi-Fi
profile can supply wireless settings through
[`k2-dev-wifi`](https://github.com/carmanspb/k2-unlocked-platform-services/blob/main/docs/k2-dev-wifi.md).

When the stock printer is connected over Wi-Fi, the A/B installer
reads the active profile and the radio country mapping. On Alpine, it can query
the running Broadcom driver with `iw` when `wl` is unavailable. It writes a private
profile for `k2-dev-wifi` under
`/mnt/UDISK/.k2-unlocked/system/platform/wifi/staged`. On the next installer
operation, the installer removes that staging profile if it remains present
and its files still match the recorded checksums.

Keep printer-specific network settings out of generic artifacts and omit
credentials and full printer identities from shared logs. For images built
with `k2-storage`, use the storage handoff and OpenRC definitions from that
image's Platform revision.

## Boot sysctl policy

The Linux base layer installs `/etc/sysctl.d/00-alpine.conf` (a printer
filesystem path). OpenRC uses this file instead of Alpine's same-named vendor
profile. The vendor file remains intact for package upgrades.

The standard K2 kernel builds in IPv6 and SYN-cookie support. The policy keeps
the IPv4, IPv6 and filesystem hardening defaults, including
`net.ipv4.tcp_syncookies=1` and IPv6 temporary-address settings. The BPF syscall
remains disabled, so the profile omits its unsupported sysctl entry. It does not
suppress errors from other sysctl files or change the service's error handling.

IPv6 availability does not establish network reachability or access policy.
Verify addressing, routes, DNS and each service's listeners on the intended
network, including any firewall rules for IPv6.

For model-specific firmware lookup and missing `clm_blob` / `txcap_blob`
messages, see [Known boot warnings and rationale](../kernel/boot-warnings.md).
Successful radio initialization is not proof of complete channel availability.

## SSH file transfers

Dropbear handles shell sessions and SFTP on the existing SSH port with the
same accounts and authentication. The base image includes Alpine's
`openssh-sftp-server` package at `/usr/lib/ssh/sftp-server`, matching Dropbear's
compiled subsystem path. Dropbear starts the helper for an SFTP session; it
has no separate OpenRC service or listening port and does not remain running
when the session ends.

Modern OpenSSH `scp` clients use SFTP by default. File-transfer clients can
therefore use either SFTP or a normal modern `scp` command. The standalone
helper does not add support for clients explicitly requesting the legacy SCP
protocol with `scp -O`.

The Alpine builder verifies the pinned package inventory, helper path, Dropbear
subsystem path, and executable helper's supported transfer operations. When
changing the SSH packages, validate an authenticated SFTP upload and download,
compare their contents, and check that closing the client ends its helper
process while Dropbear remains available for SSH. Missing subsystem errors
usually indicate a helper-path mismatch or missing executable/library; inspect
those before changing authentication or service startup.

## Inspect a running system

Run these commands from a shell on the installed system. Substitute the
interface and DNS name for the network you are checking.

| Check | Command | Expected result |
| --- | --- | --- |
| Network preparation | `rc-service k2-network status` and `rc-service networking status` | Both services report started. Inspect the interface status separately to confirm connectivity. |
| Wi-Fi association | `iw dev wlan0 link` | The interface is associated with the intended access point. |
| Address and route | `ip -br address` and `ip route` | The selected interface has an address and a default route when the network provides one. |
| DNS | `nslookup example.org` | The configured resolver returns an answer. |
| Time | `rc-service chronyd status` and `chronyc tracking` | Chrony is running. Once synchronized, its tracking output identifies a usable reference. |
