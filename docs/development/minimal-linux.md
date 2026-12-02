# Building the kernel-test root filesystem

Use this guide to build and test the restricted Linux userspace used by a paired
kernel/rootfs compatibility trial. For the normal firmware base, use the [Alpine
guide](alpine-base.md) instead. The two profiles have different startup, storage and
recovery behaviour.

The kernel-test profile contains ARMv7 hard-float musl userspace, BusyBox, Dropbear, iw,
wpa_supplicant and the signed regulatory database. Buildroot 2025.02.20 LTS supplies the
checksum-pinned packages and Bootlin toolchain; Linux 6.18.66 is a separate build.

The sequence is: build userspace, build its matching kernel/modules, assemble the trial
rootfs and boot image, then run the local VM checks. Physical deployment uses the
[kernel-test workflow](../../compatibility-check/README.md). None of the build commands
below writes printer partitions.

## Host prerequisites and userspace build

Use a Linux host with Python 3.12+, GNU make, a native C/C++ compiler, file, patch,
rsync, cpio, unzip, wget, Perl, bison and flex. Buildroot downloads its pinned package
sources; its package hashes are mandatory.

```sh
mkdir -p work/downloads
curl --fail --location --output work/downloads/buildroot-2025.02.20.tar.xz \
  https://buildroot.org/downloads/buildroot-2025.02.20.tar.xz
python3 platform/build/build-rootfs.py \
  --profile kernel-test \
  --archive work/downloads/buildroot-2025.02.20.tar.xz \
  --output work/rootfs-build --jobs 4
```

The builder checks the pinned source digest before extraction and refuses an unrelated
nonempty output directory. `--reuse` requires its marker and unchanged profile/package
inputs. Reviewed BusyBox applet changes trigger a clean BusyBox rebuild while retaining
unrelated dependencies. Edits to existing overlay files are recopied; overlay
additions/deletions require a fresh build to avoid stale target files. Outputs are
`artifacts/rootfs.squashfs`, `rootfs.tar`, the resolved configuration and a manifest.
Fixed source epoch and Buildroot's reproducible-build settings reduce incidental build
differences; compare fresh build hashes before claiming byte-for-byte reproducibility.

Profile sources live in `platform/rootfs/profiles/kernel-test/`. The command defaults to
`kernel-test` for existing callers; its artifact identifier remains `k2-minimal-ssh` so
trial assembly still requires the diagnostic rootfs. Moving from the former
`rootfs/overlay` layout requires a fresh output directory; an old target tree must not
be repurposed for a different profile. Shared package options and build hooks stay
outside the profile directory.

The exported configuration replaces the local project path with `${PLATFORM_ROOT}`. It
is a portable reference; rerun the builder to generate the actual working configuration.
The BusyBox fragment enables the block-device read-only control required by early
startup, `stat` for private SSH input checks, and `timeout` for bounded probes and log
writers.

Rootfs finalization removes the external toolchain's host-only GDB helper. Before
export, the builder checks TAR contents and metadata for build-host paths and refuses an
image that still contains them. This cleanup also runs with `--reuse`; it does not
require recompiling unchanged packages.

The libnl configure hook disables build-directory RPATHs before linking. Removing them
only from installed libraries can leave directory-length-dependent layout differences.
Changes to this hook rebuild libnl during `--reuse` while retaining unrelated packages.

## What happens when the image boots

The root is intended to mount read-only. Startup creates RAM-backed runtime mounts and
marks discovered eMMC devices read-only. An explicitly armed trial can retain its
validated inactive kernel log target; the logger protects all other partitions before
this exception is accepted. It does not run stock rc scripts, mount shared user storage,
start a login console or enable printer applications. The generic image contains no
credentials, authorized keys, printer identity or device-specific firmware.
Unprovisioned startup opens no remote service.

The restricted kernel permits only read-only SquashFS on `/dev/mmcblk0p7` for the
A-default Plus trial. It rejects another physical root before mounting it. Initramfs
support is disabled, and the only permitted init command is `/usr/sbin/k2-minimal-init`,
a path absent from stock rootfs. As PID 1 that script hands off to the bundled BusyBox
init; its later startup invocation prepares the RAM runtime. A missing entry panics
instead of falling back to stock init. These restrictions prevent a wrong-root handoff
from entering stock startup and mounting the shared overlay.

This is a base userspace artifact, **not an installable or qualified printer image**. An
authenticated SSH trial also needs private provisioning, the matching restricted kernel
and driver/firmware loading order, validated Wi-Fi configuration, and a qualified
inactive-rootfs boot/return path. The original normal slot must remain intact. Do not
infer rootfs-trial safety from a kernel-only trial or use this build command as
installation instructions.

## Storage isolation during a trial

Use the existing `compatibility-check/runtime/kernel-test` entry point for staging, trial
boot, reporting and restoration. Use its paired backend for a kernel/rootfs trial;
separate SSH partition-write commands are not an installation path.

Retain the factory partition table, roles, starts and sizes. Use the existing inactive
kernel and rootfs partitions without repartitioning or resizing. The reference Plus has
separate A/B kernel and rootfs slots, while `rootfs_data` and `UDISK` are shared. Slot
selection alone does not isolate writable state.

The reference stock `setargs_nand` template supplies `root=${nand_root}`. Changing a
partition label variable alone does not establish the kernel's root argument. The paired
backend must validate the actual boot template and root argument, use a qualified
temporary selection, and leave persistent normal selectors unchanged.

The persisted `nand_root` value can differ from the runtime eMMC root. Pin the template
and the observed original root independently; do not rewrite the template to make their
strings match.

Early read-only protection must also account for the qualified log window. The existing
logger needs write access to the marked inactive kernel tail; protecting that block node
first prevents log capture. Any exception requires the logger's payload, label, geometry
and marker checks. It must not grant write access to shared storage or the original
payload pair.

The trial must not mount or reuse stock's shared writable overlay, run its startup
overrides, or alter persistent network/account/calibration files. Runtime changes belong
in RAM. Use only the qualified bounded log mechanism for durable diagnostics, and verify
restoration of both inactive payloads and the original normal boot path through the same
workflow.

## Matching kernel

The `minimal-ssh` kernel profile is restricted to K2 Plus. It retains the diagnostic
actuator restrictions, adds built-in gzip SquashFS and PTY support, and loads the
wireless stack as modules after the rootfs firmware/database is available. It keeps the
board's USB0 host wiring; it does not configure a USB gadget. The candidate must match
the live board and its host-port connection state before a hardware trial.

```sh
python3 kernel/build/build-kernel.py --profile minimal-ssh --model k2-plus \
  --source-archive work/downloads/linux-6.18.66.tar.xz \
  --output work/minimal-kernel --jobs 4
```

Module packaging needs the host `depmod` tool from kmod. `modules.tar` includes the
matching release directory, the wireless modules and dependency indexes. The profile
rejects embedded firmware/initramfs, additional module families, an embedded root
partition, writable-root arguments and actuator interfaces. The builder accepts only K2
Plus for `minimal-ssh`; the paired trial backend also requires the qualified A-default
layout. Standard Pro kernel output is not interchangeable with this profile. See
[model-specific qualification](kernel-validation.md#model-specific-qualification). It
selects watchdog-first normal restart; qualify the full-OS return path independently for
the target board and payloads through the compatibility tool.

Use the [kernel compatibility workflow](../../compatibility-check/README.md), [recovery
requirements](../recovery/kernel-test.md), and the [hardware validation
procedure](kernel-validation.md) when preparing a trial.

Sources: [Buildroot downloads](https://buildroot.org/download.html) and [Buildroot
external-tree/manual guidance](https://buildroot.org/downloads/manual/manual.html).

## Paired staging and restoration

The paired transaction API in `pair_storage.py` and `pair_transaction.py` provides
bounded-memory backups, staging and restoration. These modules have no separate
installer or boot command. A `kernel-test` backend must qualify image formats, hardware
and the recovery route before calling them.

A fresh guard checks machine identity, factory layout, mounted/held exclusions, normal
boot selectors, idle/zero heater targets and all four payload hashes. Both inactive
payload backups must pass independent source and file readbacks before staging. A
changed inactive payload invalidates the saved starting state. Durable intent precedes
each write; the original/default pair cannot receive a write handle. Candidate and
target hashes are checked without loading a rootfs partition into RAM.

Staging writes the image prefix and preserves the unused partition tail. Restoration
writes both complete original payloads and verifies their hashes. An interrupted stage
must be restored before another stage attempt. Interrupted restoration can be retried
from the same backups; corrupt backups, identity or protected-state changes stop further
writes. Rechecking completed restoration verifies bytes without rewriting them.

The transaction API handles storage, not boot selection or final cleanup. The outer
workflow verifies the one-time route, collects evidence before replacing the log-bearing
kernel, restores temporary boot state and checks the original services. Backups remain
available until those checks pass too.

## Trial rootfs assembly

Combine the matching modules, rootfs and bounded log/return tools with the pinned
Buildroot ARM musl GCC 13.3.0 toolchain:

```sh
python3 compatibility-check/build/prepare-minimal-rootfs.py \
  --kernel work/minimal-kernel/artifacts/k2-plus/minimal-ssh \
  --rootfs work/rootfs-build/artifacts \
  --cc work/rootfs-build/build/host/bin/arm-linux-gcc \
  --output work/minimal-trial
```

The output contains SquashFS, TAR and a source/input manifest. Generic assembly contains
no private SSH provisioning. It fixes filesystem timestamps and verifies that the image
fits the existing 300 MiB rootfs slot. Installation remains gated by the paired
`kernel-test` workflow and its independent recovery qualification.

### Private Wi-Fi and SSH provisioning

`kernel-test --baseline` records optional `wifi_regulatory` observations from the
read-only `iw reg get` and `wl -i wlan0 country` commands. It keeps kernel domains and
firmware country codes/revisions, without scan results or network configuration files.
Unavailable or conflicting observations remain explicit; the capture does not change the
printer's country setting or ask for one. These observations do not replace the existing
identity and partition checks.

#### Preparing the private profile

Prepare credentials on the build host with
`compatibility-check/build/minimal-private-profile.py`. Supply `--baseline` with the private
stock baseline. Its global domain and active radio country mapping are reused
separately, without a country prompt. For example, global `00` remains `00` when the
radio uses `CN/CN`, revision `38`. Unavailable or conflicting observations stop
preparation. The interactive prompts read the SSID, WPA2 passphrase and SSH login
password without echoing them. Required inputs are `--host-key` (an owned, mode-0600
Dropbear Ed25519 server key), and `--wireless` (validated same-printer firmware/NVRAM
inputs from `wireless-diagnostic.py`). Use `--output` for a new private directory
outside every Git checkout. Replace earlier `--country` commands with `--baseline` and
regenerate profiles prepared with a manually selected country.

The password-only v2 profile preserves the observed WLAN MAC and stores a salted SHA-512
SSH password hash, generated with host OpenSSL. It stores the WPA PSK, which remains a
credential even though the passphrase is absent. Keep the entire profile private.
Recreate earlier key-based profiles; they are not accepted. No stock account or network
files are collected by this preparation command.

Pass `--private-profile <PRIVATE_PROFILE>` to `prepare-minimal-rootfs.py` and place its
output outside Git. These rootfs images contain credentials and printer identity. They
are not distributable release artifacts. Boot preparation requires an additional
explicit `--allow-private` and an output outside Git. These are host preparation
commands; deployment still uses `kernel-test`.

#### Association and regulatory checks

On startup, Wi-Fi requires protected storage, an armed return worker, the expected MAC
and a matching runtime regulatory country before association. Startup allows five
seconds for registration and verifies the reference SDIO device and `brcmfmac` driver.
If needed, it restores the observed stock MAC on the down interface and requires an
exact readback. This setting lasts only for that boot. The trial takes the interface
down and verifies that no association remains. WPA handshaking runs in the userspace
supplicant; startup refuses a radio that still advertises firmware PSK-handshake
offload. Regulatory checks require the requested global country. Non-self-managed PHY
domains `00` (world) and `99` (driver custom rules) can coexist with that country.
Conflicting country codes or self-managed domains without the requested country block
association. Failure logs contain only domain codes and PHY indices. An observed
firmware mapping is supplied through the private NVRAM input and verified with a fixed
GET-only country query. World-domain profiles require this radio readback. Both settings
are checked again after DHCP before SSH starts; the supplicant receives the global
domain, not the radio country. World-domain profiles opt into the driver's
`ignore_country_ie=1` setting and require its readback before association. This keeps
access-point country hints from replacing the captured global domain or radio mapping.
The driver option defaults to off; profiles with a concrete global country leave it off.
DHCP configures only the trial WLAN and RAM resolver. SSH starts after DHCP
qualification. Failures record fixed stage names without SSIDs or credentials; the
independent return worker remains responsible for the bounded trial.

#### Network evidence and return timing

The paired report lists observed regulatory, association, DHCP, network-startup and
SSH-daemon markers under `network_observations`. These describe local startup only.
`authenticated_wifi_ssh` remains unverified by that report; qualification also requires
an observed authenticated SSH session over Wi-Fi. Boot/restoration success alone does
not qualify networking.

The return worker requires all three explicit trial flags, the expected kernel release,
a read-only SquashFS root and the expected inactive root device. Its hardware scope is
the A-default K2 Plus with B as the trial pair. It arms return before optional log
capture or networking. The reference hardware deadline is 90 seconds after userspace
startup; the VM uses 15 seconds. A RAM completion marker can request earlier return.
Early/final log writers have separate limits; logging failure still reaches the reboot
request. Boot failure before userspace and a failed restart still require the documented
power-cycle fallback.

## External-root boot image

Prepare the Android v2 kernel image separately from the rootfs:

```sh
python3 compatibility-check/build/prepare-minimal-boot.py \
  --kernel work/minimal-kernel/artifacts/k2-plus/minimal-ssh \
  --rootfs work/minimal-trial --output work/minimal-paired-boot
```

The preparer verifies artifact hashes, embedded kernel configuration, module matching,
SquashFS format and slot fit. It puts the same explicit read-only `root=/dev/mmcblk0p7`
arguments in the header and appended tree, without the initramfs diagnostic arguments.
Other device-tree properties and reservations remain intact. This image supports only an
A-default Plus with B as the trial pair; it is marked non-installable until paired boot
and recovery are qualified. Preparation does not access the printer or replace the
`kernel-test` installer.

The stock-compatible [image guard](../../compatibility-check/runtime/pair_image.py) checks
the Android layout, exact zImage boundary, payload digest and matching root arguments in
both tree copies. The [recovery proof
guard](../../compatibility-check/runtime/pair_recovery.py) requires a completed stock-only
paired restoration control for the same serial, MAC, factory layout, all four original
payloads, boot environment and transaction implementation. Changed inputs require
requalification. These prerequisites do not establish physical boot, Wi-Fi or
automatic-return compatibility.

The paired report requires kernel log evidence of the accepted root policy and the
unique init entry, in addition to the expected read-only rootfsB mount.

## Local ARM VM checks

Run the matching kernel and rootfs in full-system QEMU before a printer trial. The
rootfs smoke check verifies read-only startup, wireless module loading and the signed
regulatory database. Add `--ssh --qemu-user <qemu-arm>` to test the SSH startup path
with a synthetic password and generated temporary host key. This mode binds a random
host port on loopback, pins the generated host key, verifies password login, rejects an
incorrect password and public-key login, and checks that stock shared mounts are absent.
The VM uses a synthetic Ethernet interface; it does not test physical Wi-Fi.

```sh
python3 compatibility-check/build/smoke-minimal-rootfs.py \
  --kernel work/minimal-kernel/artifacts/k2-plus/minimal-ssh \
  --rootfs work/rootfs-build/artifacts \
  --qemu /usr/bin/qemu-system-arm --qemu-user /usr/bin/qemu-arm \
  --ssh --output work/minimal-vm-check
```

SSH starts only after private provisioning and separate RAM storage-ready and
network-ready gates. The storage marker is written after block protection succeeds. It
uses Dropbear on ports 22 and 2222 with password-only root login and no TCP forwarding.
Startup checks a bounded loopback SSH identification before marking the server ready; a
live process alone does not establish readiness. Physical network access and
authentication still require a pinned-host-key client check. The restricted base
configures `127.0.0.1/8` before declaring base readiness. The independent trial return
worker is armed before that network setup. The private bounded logs include the trial's
DHCP IPv4 address and the local SSH identification probe. They contain no Wi-Fi password
or SSH password and are excluded from the concise issue ZIP. Public-key login is
disabled at compile time. The private password hash is applied to a RAM-backed
shadow-file mount; stock account files are untouched. Dropbear's multiuser support must
remain enabled to match `CONFIG_MULTIUSER` in the kernel, even though root is the only
interactive account. Disabling it causes the server to reject connections before sending
its SSH identification. Server host keys remain necessary for SSH encryption and are
copied into RAM. Generic builds contain neither private provisioning nor a listener. VM
success does not qualify the printer's inactive-rootfs boot, physical network or
recovery path.

For an assembled trial rootfs, add `--trial-return` and point `--rootfs` at
`work/minimal-trial`. The VM uses a disposable GPT disk and boots its rootfsB. It checks
both CRC-protected log records, the reboot request and unchanged bytes outside the
reserved log records. Combine with `--ssh` to exercise return after completed login
checks; omit it to exercise deadline expiry. The refusal case `--trial-return
--trial-case unarmed` verifies that the entire disposable disk remains unchanged while
log writes are refused and reboot is requested. These checks do not qualify physical
slot selection, stock return or paired payload restoration.

Check the paired image at the stock header load addresses with an external root:

```sh
python3 compatibility-check/build/smoke-stock-addresses.py \
  --image work/minimal-paired-boot --rootfs work/minimal-trial \
  --qemu /usr/bin/qemu-system-arm --dtc /usr/bin/dtc \
  --mode svc --output work/minimal-handoff-svc
```

Repeat with `--mode hyp` and a separate output directory. The VM substitutes its own
device tree and virtio root-device argument, while retaining the candidate kernel,
payload size and load addresses. It checks decompression, tree selection,
reserved-memory sentinels, read-only external root startup, early/final logs, the return
request and unchanged disk bytes outside the log window. The actual paired image
supplies the log guard on the disposable disk. A missing memory sample after VM restart
is reported as unobserved. These checks do not execute the stock bootloader or qualify
physical root selection or power-cycle recovery.

Test wrong-root and init failures on disposable VM disks:

```sh
python3 compatibility-check/build/smoke-root-isolation.py \
  --kernel work/minimal-kernel/artifacts/k2-plus/minimal-ssh \
  --rootfs work/minimal-trial --qemu /usr/bin/qemu-system-arm \
  --case active-root --output work/minimal-reject-active-root
```

Repeat in fresh output directories with `wrong-init`, `missing-init` and `wrong-fstype`.
The harness installs a harmless stock-init trap in its disposable image, checks the
specific kernel rejection and verifies that no disk bytes changed. Only the missing-init
case may mount the expected read-only root first. Its early console is a QEMU device; no
printer or serial cable is involved.
