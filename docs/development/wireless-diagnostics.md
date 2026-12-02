# Checking wireless firmware initialization

This guide adds a private same-printer firmware/NVRAM bundle to the restricted K2 Plus
initramfs. It checks radio initialization and identity reporting without bringing the
interface up or joining Wi-Fi. To test association and SSH, use the [external-root
trial](minimal-linux.md) instead.

You need a matched radio/driver identification, reviewed firmware and the same printer's
NVRAM and observed WLAN address. The default initramfs has no radio firmware. This
bundle path rejects Pro and base K2; it is not a generic wireless installer.

For BCM4345 revision 9, the pinned driver selects `brcmfmac43456-sdio`. Match that
request with the board's stock input and firmware identifier. A matching filename or
chip family alone does not establish calibration or firmware compatibility.

## Inputs and identity

Keep the selected stock firmware, NVRAM and observed WLAN identity private. The preparer
checks bounded regular files, board/regulatory fields, duplicate keys, unexpected
identity/credential fields and integrity. These checks do not establish firmware
compatibility, calibration correctness or redistribution rights.

The identity input is a private JSON object with exactly these fields:

| Field | Value |
| --- | --- |
| `model` | `k2-plus` |
| `source` | `observed-stock-wlan0` |
| `mac` | The existing stock WLAN interface address, in lowercase colon notation |

This records observed network identity, not proof of secure factory storage. Do not
generate an address or use another printer's identity. Preserve the distinction between
factory storage and helper fallbacks in the [identity
reference](https://github.com/carmanspb/k2-unlocked/blob/main/docs/stock-creality/identity-and-user-data.md).

The bundle retains the original firmware and NVRAM bytes. Assembly adds only
`local-mac-address` to the existing Wi-Fi function node. It refuses conflicting identity
properties and checks that all other tree properties and reservations remain unchanged.
The pinned driver obtains the platform MAC through that node and overrides the template
MAC in its RAM NVRAM representation. Calibration source files are not edited.

The image includes a private expected-address file outside the HTTP report. After
startup, it reports only `wireless-stock-identity-match`,
`wireless-stock-identity-mismatch` or `wireless-interface-unavailable` through the
private startup/USB log. It neither changes a runtime address nor enables the wireless
interface. An identity mismatch leaves initialization unqualified; association testing
depends on resolving it.

Set and export `PRIVATE_TRIAL_DIR` to a mode-0700 directory outside every Git checkout
for commands that use it. Keep identity-bearing images, firmware inputs and raw evidence
there.

## Build

Supply audited files from the same printer in a private input directory. Use a fresh
bundle directory:

```sh
umask 077
python3 compatibility-check/build/wireless-diagnostic.py \
  --firmware "$PRIVATE_TRIAL_DIR/inputs/firmware.bin" \
  --nvram "$PRIVATE_TRIAL_DIR/inputs/nvram.txt" \
  --identity "$PRIVATE_TRIAL_DIR/inputs/identity.json" \
  --output "$PRIVATE_TRIAL_DIR/wireless-bundle"
python3 compatibility-check/build/build-diagnostic-userspace.py \
  --archive work/downloads/busybox-1.37.0.tar.bz2 \
  --output "$PRIVATE_TRIAL_DIR/wireless-userspace" \
  --wireless-bundle "$PRIVATE_TRIAL_DIR/wireless-bundle"
python3 kernel/build/build-kernel.py --profile diagnostic --model k2-plus \
  --initramfs "$PRIVATE_TRIAL_DIR/wireless-userspace/artifacts/initramfs.cpio" \
  --source-archive work/downloads/linux-6.18.66.tar.xz \
  --output "$PRIVATE_TRIAL_DIR/wireless-kernel"
python3 compatibility-check/build/prepare-diagnostic.py --model k2-plus \
  --kernel "$PRIVATE_TRIAL_DIR/wireless-kernel/artifacts/k2-plus/diagnostic" \
  --userspace "$PRIVATE_TRIAL_DIR/wireless-userspace/artifacts" \
  --wireless-bundle "$PRIVATE_TRIAL_DIR/wireless-bundle" \
  --output "$PRIVATE_TRIAL_DIR/wireless-image" --device-tree appended --slot-log
```

The bundle has fixed filenames and private permissions. Userspace, kernel and image
manifests mark the identity-bearing artifacts; the builders protect their output
directories. The assembler checks bundle/source provenance, exact initramfs contents and
the guarded appended-tree path. It rejects a private userspace artifact without its
explicit matching bundle.

These artifacts contain printer identity. Do not publish the bundle, kernel cache,
images, manifests, hashes or raw captures. They are not a distributable release. Publish
source changes, synthetic test fixtures and sanitized results. Check redistribution
rights and preserve per-printer identity when preparing distributable inputs.

## Verification boundaries

### Optional capability report

Build the static query tool from [upstream iw
6.17](https://www.kernel.org/pub/software/network/iw/) and the pinned [OpenWrt
libnl-tiny
source](https://github.com/openwrt/libnl-tiny/tree/40493a655d8caa2ccf5206dde1e733abe2920432).
The builder verifies both archive checksums and refuses modified source files in a
reused cache. It needs CMake, Make and an ARM GNU cross compiler.

```sh
python3 compatibility-check/build/build-iw.py \
  --iw-archive work/downloads/iw-6.17.tar.xz \
  --libnl-archive work/downloads/libnl-tiny-40493a655d8caa2ccf5206dde1e733abe2920432.tar.gz \
  --output work/iw-build
```

Pass `--wireless-query work/iw-build/artifacts` to **both** the userspace builder and
image assembler above. Rebuild the kernel with that userspace archive. The assembler
checks the query artifact's source pins, static ARM format, checksum and matching
userspace provenance. The option requires the private same-printer wireless bundle.

The capability reporter runs `iw phy` after the interface address matches stock and its
flags show it is down. It does not scan, associate, enable the interface or change
regulatory settings. The query gets eight seconds before termination and two more before
forced termination. Captured output is limited to 32 KiB and stays in the private
startup/USB log. A report reaching that limit may be truncated even if the command
completed; compare only complete reports below the limit. Reported channels describe
driver capabilities, not RF performance or regulatory approval.

The query-enabled image also includes a fixed regulatory reporter. It rechecks identity
and interface-down state, then reads `iw reg get` and the firmware's `country` and
`clmver` values through the pinned mainline brcmfmac vendor ABI. Both firmware requests
use `GET_VAR` with `set=0`, bounded return lengths and fixed request files. No arbitrary
command input is accepted. Each query has the same eight-second termination/two-second
kill limits, an 8-KiB private output cap and a separate completion status. A response
reaching its cap may be truncated. Failure of one query does not prevent the remaining
queries.

The upstream ABI is defined in Linux 6.18.66's
[`vendor.h`](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/drivers/net/wireless/broadcom/brcm80211/brcmfmac/vendor.h?h=v6.18.66)
and
[`vendor.c`](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/drivers/net/wireless/broadcom/brcm80211/brcmfmac/vendor.c?h=v6.18.66).
The diagnostic's request headers and their fixed getter names are checked by the
regression suite. The reporter is specific to this driver ABI; do not send these
requests to stock's vendor driver.

The ARM reporter smoke test covers success, command failure, timeout, oversized output
and refusal to query when identity or interface-state checks fail. It uses a mock query
process; it does not qualify real nl80211 or wireless hardware.

### Trial checks

Before a live trial, run the regression suite, image integrity checks, exact tree-delta
audit, bootloader/ARM selection audits and SVC/HYP startup checks. Exercise the actual
ARM BusyBox reporter as well; this catches unsupported shell features that host-shell
tests can miss:

```sh
python3 compatibility-check/build/smoke-wireless-report.py \
  --userspace "$PRIVATE_TRIAL_DIR/wireless-userspace/artifacts" \
  --qemu qemu-arm --output "$PRIVATE_TRIAL_DIR/arm-wireless-report.json"
```

The reporter check uses synthetic files and no network operations. QEMU boot tests
substitute their hardware tree and cannot qualify SDIO initialization or MAC
preservation. On hardware, check firmware initialization, identity match and the absence
of a wireless link-up operation; retain missing-file and clock errors as unresolved
findings.

Check the regulatory helper separately with actual ARM BusyBox and a mock `iw`:

```sh
python3 compatibility-check/build/smoke-wireless-regulatory.py \
  --userspace "$PRIVATE_TRIAL_DIR/wireless-userspace/artifacts" \
  --qemu qemu-arm --output "$PRIVATE_TRIAL_DIR/arm-regulatory-report.json"
```

This covers fixed arguments, identity/down-state refusal, query failure, timeout and
output limits. It does not exercise firmware. An absent external CLM file alone does not
prove that firmware lacks CLM data; compare the firmware's reported version and country
as well. Stock's global domain and radio mapping are separate observations; neither
identifies the printer's physical operating region by itself.

After the scheduled cold return, verify original A/B hashes, full boot environment,
clear one-time state, stock USB, idle/zero targets, unchanged stock component files and
the original stock WLAN identity. These checks do not establish RF performance,
association, long-term stability or full printer functionality.

Use the [hardware validation procedure](kernel-validation.md) to define acceptance
criteria; record outcomes in the relevant PR or release record.
