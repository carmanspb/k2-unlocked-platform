# Building a static diagnostic Wi-Fi runtime

Use this guide when the supervised initramfs needs a smaller WPA2 supplicant bundle. It
builds a static ARM executable instead of extracting the stock binary and its
shared-library closure. The normal Alpine networking stack is separate.

This development profile covers WPA2-PSK. Enterprise EAP, WPA3, WPS, access-point mode
and DBus integration are outside its test scope. A smaller runtime still needs the same
boot-layout and hardware checks as the larger bundle.

## Build and package

The builder pins [upstream wpa_supplicant 2.12](https://w1.fi/releases/) and the same
OpenWrt libnl-tiny archive used by the diagnostic iw tool. It checks source archive
hashes and unchanged cached source files. Compiler path mapping, a fixed source epoch
and an explicit configuration keep build paths and incidental Git metadata out of the
binary.

```sh
python3 compatibility-check/build/build-wpa.py \
  --archive <WPA_SUPPLICANT_2_12_ARCHIVE> --libnl-archive <PINNED_LIBNL_TINY_ARCHIVE> \
  --output work/diagnostic-wpa
python3 compatibility-check/build/operator-diagnostic.py \
  --static-supplicant work/diagnostic-wpa/artifacts --output work/lean-operator-runtime
```

Use `--operator-runtime work/lean-operator-runtime` in the usual userspace builder and
image assembler, then rebuild the kernel with the new initramfs. Static runtime bundles
contain one executable and no stock shared libraries. The existing stock-extraction
option remains available. The loader rejects dynamic ELF files, extra static-runtime
files, altered binary hashes, and mismatched source/configuration provenance.

The executable uses internal crypto and retains the normal entropy path. The fixed
helper accepts a derived WPA2 PSK, writes `proto=RSN` and `update_config=0`, and
supplies the profile in RAM. Configuration-write code remains compiled because removing
it also rejects that explicit `update_config` field. The helper never issues a save
command. An internal marker selects direct execution for the static binary; stock
bundles still use their matching loader and libraries.

The no-driver backend is included for offline parser checks only. The live helper fixes
the backend to nl80211. Test the actual ARM executable without a radio:

```sh
python3 compatibility-check/build/smoke-static-wpa.py --runtime work/diagnostic-wpa/artifacts \
  --qemu <QEMU_ARM> --output work/static-wpa-smoke.json
```

The test uses a private local Unix socket, verifies version/backends and
PING/STATUS/TERMINATE, accepts a synthetic WPA2 configuration, rejects an invalid
synthetic key, and checks that configuration files are unchanged. The no-driver
interface is deliberately not a successful association test. Named Unix control groups
are outside this fixed-path profile. No network credentials, device identity or printer
connection are needed for these checks.

Measure complete initramfs and zImage sizes as well as the runtime. A smaller binary
does not by itself qualify RF behavior or prove a boot fix. Repeat the [stock-address
boot tests](boot-layout-validation.md), including preservation of coprocessor memory,
for each changed payload. The USB0 camera/control sharing constraint still applies.

## Audit the path before the restart handler

```sh
python3 compatibility-check/build/audit-shutdown-path.py --vmlinux <CANDIDATE_VMLINUX> \
  --output work/shutdown-path-audit.json
```

This executes the compiled ARM `kernel_restart`, `kernel_restart_prepare` and
`machine_restart` dispatch with modeled services. It checks normal and synthetic-stall
paths through reboot notifiers, usermode-helper disabling, device shutdown,
restart-preparation notifiers, CPU migration, syscore shutdown, logging, secondary-CPU
stopping and entry to the restart chain.

Notifier bodies, real device callbacks and CPU stopping are not executed. The audit
stops before the restart chain; the separate [watchdog audit](watchdog-restart.md)
covers the compiled reset-programming routine. Neither audit identifies which hardware
callback stalled during a live trial. A saved pre-reboot intent marker shows that
restart was requested, not that the watchdog handler executed.
