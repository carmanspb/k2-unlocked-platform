# Configuring platform networking and time

This guide covers the normal Alpine system's network integration. ifupdown-ng and its
DHCP integration manage addresses, routes and resolver updates; wpa_supplicant
associates Wi-Fi, and Chrony synchronizes time. Running a second DHCP client for an
interface would create competing route and DNS changes.

Before testing a composed image, prepare its private settings and the model's
firmware/NVRAM inputs. The generic base configures loopback only. All absolute paths
below are printer filesystem paths.

## Preparing the network configuration

The validated [storage handoff](../architecture/platform-storage.md) may supply:

| File | Format |
| --- | --- |
| `platform/network/interfaces` | Standard ifupdown-ng interfaces configuration. |
| `platform/network/wpa_supplicant.conf` | Standard private wpa_supplicant configuration. |
| `platform/network/chrony.conf` | Optional standard chrony configuration. |

Each imported file must be a root-owned `0600` regular file with one hard link, not a
symlink, and at most 64 KiB. `k2-storage` copies these settings to its private RAM
runtime directory. Do not log or include them in release artifacts. Network
configuration is administrator-controlled: normal interfaces files can contain
privileged hooks and must never be accepted from an untrusted client.

Without an interfaces file, only loopback is configured. Without a chrony file, the
package default is used. No wireless network or password is inferred. For example, the
private interfaces file can contain:

```text
auto lo
iface lo inet loopback

auto eth0
iface eth0 inet dhcp

auto wlan0
iface wlan0 inet dhcp
    use wifi
    wifi-config-path /run/k2-unlocked/wpa_supplicant.conf
```

Use the ifupdown-ng Wi-Fi executor for this configuration; do not also enable a separate
wpa_supplicant service for the same interface. Radio firmware, board power setup and
driver/regulatory compatibility need K2-specific qualification. Do not claim association
or country-setting compatibility from an interfaces-file parse check alone. Keep
wireless credentials separate from generic defaults.

## Radio firmware and activation

The base filesystem supplies network tools and regulatory data, not a universal board
calibration file. The distribution must compose the selected kernel's `modules.tar` with
approved firmware and this printer model's NVRAM before Wi-Fi can be accepted. Alpine
firmware packages can supply compressed radio binaries; the standard kernel supports
their Zstandard format. Do not substitute a Raspberry Pi or other board's NVRAM merely
because the chip is BCM43456.

The base modprobe configuration blacklists automatic `brcmfmac` loading. The
distribution's reviewed activation path must prepare firmware, calibration and the
preserved radio identity before explicitly loading that module and starting networking.
Merely installing a firmware package does not complete that contract. The ordinary
interface and DHCP lifecycle remains owned by ifupdown-ng.

Stock global regulatory settings and firmware country/revision settings are distinct
inputs. Preserve and verify both from the supported model's baseline; do not guess a
location from an SSID or overwrite them with another board's defaults. The normal-image
firmware/identity handoff and physical radio behavior require distribution integration
and hardware qualification. Generic base images do not perform that activation
automatically.

## Ethernet identity

The private seed builder supports an explicit `--stock-baseline` import of the observed
Ethernet MAC only. It does not copy the baseline or Creality account material. The
distribution must establish that the baseline belongs to this printer. An imported MAC
is private identity data.

The `system/platform/network/eth0.mac` seed field is retained as input for distribution provisioning;
OpenRC does not apply it automatically. Put an approved address in the private
interfaces configuration using ifupdown-ng's supported `hwaddress` option before
bringing that interface up. A random replacement address would change the printer's
identity. Physical identity preservation must be compared with the same device's
baseline.

## Restarting and checking the network

Use `rc-service networking restart` for a deliberate network restart, accounting for
loss of the current SSH connection. `rc-service chronyd restart` manages time. Internet
access is not required for OS health acceptance; DHCP, DNS and local connectivity can be
tested against a controlled VM network. Clock synchronization requires a reachable
configured time source; inspect chrony's status separately from whether its process is
running.

OpenRC provides RAM-backed `/run`; the base fstab also mounts `/tmp` and `/var/log` in
RAM. Normal runtime still requires a writable resolver/system layer, which the
distribution owns. A read-only base image alone does not provide persistent package
installation: apk requires a writable system layer owned by Unlocked, separate from the
stock overlay. Qualify that integration without modifying stock/shared configuration.
