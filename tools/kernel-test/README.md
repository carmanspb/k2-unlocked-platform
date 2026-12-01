# Kernel compatibility check

`kernel-test` is the stock-firmware entry point for checking a candidate kernel without a USB connection. Download and unpack a complete release bundle once; `--start` and `--report` verify local files and do not download dependencies.

## Initial setup

The runtime uses Python 3.9 or newer with `ssl`, `urllib` and `zipfile`. Official K2 Plus 1.1.8.0 contains ARM32 Python 3.9.12. Validate the tool with that interpreter and its standard library extracted from the hash-verified official image, independently of the Python installed on a development printer. Include ZIP compression/readback and runtime imports. Each firmware/model combination requires its own stock-runtime validation.

Run this from stock firmware over SSH to install the newest published kernel-test bundle.

```sh
python3 -c 'import urllib.request; exec(compile(urllib.request.urlopen("https://raw.githubusercontent.com/carmanspb/k2-unlocked-platform/bootstrap/base/tools/kernel-test/installer/install.py",timeout=60).read(131072),"kernel-test-install.py","exec"))'
```

Automatic selection includes published alpha and beta releases. The installer
chooses an exact tag and requires a boot workflow in its verified bundle.
To test a specific release, use the pinned command instead:

```sh
RELEASE='<RELEASE_TAG>'
python3 -c 'import sys,urllib.parse,urllib.request; exec(compile(urllib.request.urlopen("https://github.com/carmanspb/k2-unlocked-platform/releases/download/"+urllib.parse.quote(sys.argv[2],safe="")+"/kernel-test-install.py",timeout=60).read(131072),"kernel-test-install.py","exec"))' --release "$RELEASE"
```

The optional installer downloads `kernel-test.zip` and its SHA-256 checksum from that release, checks the repository/tag and all file hashes, and installs a private folder at `/mnt/UDISK/k2-unlocked/kernel-test` (**printer filesystem path**). It uses stock Python's ZIP support; no `zip` or `unzip` command is needed. An unavailable release stops setup with a clear error. Existing installations are never overwritten, so recovery files cannot be replaced by running setup again. HTTPS and a trusted release source are required; SHA-256 checks establish consistency, not an independent publisher signature.

A bundle can also be supplied through a separate download/unpack process. The installed folder must contain `release.json` and every file listed in it. The runtime verifies required files and their checksums on every invocation. Missing, modified or unsafe paths stop execution; the runtime never fetches replacement files.

```sh
cd /mnt/UDISK/k2-unlocked/kernel-test
./kernel-test --info
./kernel-test --start
# After the check returns to the original firmware, reconnect through SSH:
./kernel-test --report
```

The setup-only bundle built from this directory has no qualified kernel trial backend. Its `--start` and `--report` commands stop without accessing printer hardware. A release must supply a qualified workflow and its reviewed recovery-guide URL before these stages can execute.

## Checking stock inventory first

The baseline stages are available in a setup bundle without enabling a kernel trial:

```sh
./kernel-test --baseline
./kernel-test --verify-baseline
```

The first command saves a private, allowlisted stock inventory, including the running Python version and pointer width. The second captures it again and compares hardware identity, kernel hashes, slot selectors, partition geometry and device bindings. A missing field is inconclusive. A pass establishes inventory repeatability, not kernel compatibility or recovery. These stages never change boot settings, partitions, services or hardware controls. The saved inventory contains the machine serial and MAC addresses; no account or Wi-Fi configuration files are collected.

## Workflow contract

A qualified release adds a checksum-listed `workflow.py`. The entry point checks the complete package before loading it. Its interface is listed below. `start` and `report` return integer process exit codes; nonzero means failed, blocked or inconclusive.

- `preflight(package_dir, state_dir)`: capture an allowlisted stock baseline privately, identify the original/inactive slots and machine, and return `safe_to_trial`, `model`, `serial_number`, `mac_address` and `kernel_build`. It must not stage a kernel or modify boot settings. Unknown critical wiring, voltages, slots or recovery behavior blocks the trial.
- `start(package_dir, state_dir, receipt)`: run only after the entry point displays the risk/privacy warning and records explicit acceptance for this serial number, MAC address and kernel. Back up the inactive kernel and complete boot settings, verify staging and request a one-time boot. Preserve the original normal boot selection, whether A or B. Collect bounded logs and attempt an automatic return to the original firmware. Never command motion, homing, probing or heating.
- `report(package_dir, state_dir)`: complete restoration, verify the original boot path and protected state, then print a short result. Missing evidence is inconclusive. Failed/inconclusive checks produce one issue ZIP; successful checks keep only the report. Clean only files owned by this run after restoration is verified. Failed restoration retains private backups.

A trial uses one batched set of compatible checks. Normal operation needs no USB connection. If stock SSH has not returned within the displayed limit (set by the installed release manifest), the user power-cycles the printer, reconnects and runs `--report --manual-recovery`. This records the fallback and makes the overall workflow fail even if the kernel checks passed; it produces an issue ZIP.

Regular Ethernet checks only inventory the controller, driver and available
link state. They need no connected cable, internet connection or second machine.
Traffic stays untested unless a developer explicitly configures the separate
[cabled peer check](../../docs/development/peripheral-diagnostics.md#optional-cabled-ethernet-peer).
Wi-Fi connectivity checks have their own requirements; Ethernet inventory
does not replace them.

The consent receipt records full serial number, MAC address, kernel/build, release, UTC acceptance time, warning version/hash and the typed acknowledgment. The report and issue ZIP retain the machine identifiers and warn users before sharing them. No Wi-Fi passwords, Creality account details/tokens, SSH credentials or other personal account information may be collected. Do not copy account files, raw configuration dumps or private recovery backups into a report archive.

## Preparing setup assets

From the repository root:

```sh
python3 tools/kernel-test/host/release-package.py --release '<RELEASE_TAG>' --output work/kernel-test-release
```

This creates `kernel-test-install.py`, `kernel-test.zip` and `kernel-test.zip.sha256`. It does not publish them or include a kernel image. A qualified release pipeline must add its reviewed workflow and complete generic payload, list every distributed file in `release.json`, set `workflow_qualified` only after qualification, and supply `recovery_url`. Private identity-bearing development images are not release payloads.

Low-level kernel diagnostic assets live in [`runtime/diagnostic`](runtime/diagnostic). Build and hardware qualification details remain in the [diagnostic guide](../../docs/development/diagnostic-image.md).

## Development backend and automatic return

Private qualification may set `moonraker_port` to `7125` or `7126` for the
reviewed local status service. The default is `7125`. All idle, motion and heater
checks use that explicit loopback endpoint; an unavailable or unsafe response
blocks the operation without trying another service.

`workflow.py` implements the guarded development backend. It is excluded from setup-only release bundles. Packages declare `trial_kind: "kernel-only"`; the backend rejects paired kernel/rootfs trials before preflight. Kernel-only recovery evidence cannot authorize a rootfs write. The backend accepts only the K2 Plus configuration with A as the original/default slot; other active-slot arrangements are blocked. Supporting either original slot requires separate qualification, not swapping partition names in a release manifest.

A private development bundle pins the stock hardware-tree hash, original kernel hashes, identity, slot geometry and selectors, and includes the same printer's private wireless inputs. It is not distributable. Local package checks cover the backend, qualification data, slot-log reader and candidate image before execution. A nonblocking lock prevents concurrent trial/report operations.

With `--kernel-test`, the candidate uses two independent CRC-checked checkpoints in the explicitly marked inactive B tail: early startup and the final inventory. Other partitions are protected read-only. Shared userdata is not mounted and USB logging is not started. As soon as its checks finish, or at the independent 90-second deadline, it attempts to commit bounded final evidence, protects the log partition, and invokes `reboot -f`; the log-write attempt has its own 20-second timeout. This performs a kernel restart, not a physical power cycle. A hang before the timer starts, a kernel crash or an unsupported restart mechanism can still require manual recovery. See [recovery steps](../../docs/recovery/kernel-test.md).

The report requires both checkpoints, the expected kernel, completed checks, required device/sample markers, a new original-firmware boot, unchanged protected kernel bytes and verified restoration. Missing evidence is inconclusive; an observed kernel fault or unexpected protected-byte change fails. Saved reboot intent and a later stock boot do not by themselves prove whether return was automatic or followed a manual power cycle.

Baseline schema 2 includes factory partition start sectors, sizes, labels and
major/minor device numbers. It discards unrelated raw uevent fields. A schema-1
baseline cannot verify a schema-2 capture; keep existing recovery state intact
and capture a fresh baseline in a separate clean package before requalification.

## Paired kernel/rootfs workflow

A paired development bundle uses `trial_kind: "kernel-rootfs"` and a separate
`paired_workflow_qualified: true` opt-in. The setup-only builder does not enable
it. The verified manifest must include the paired backend, image/recovery guards,
both payloads, two-phase logger, qualification inputs and `WARNING-PAIRED.txt`.
Installation and commands use the same installer and `./kernel-test --start` /
`./kernel-test --report` entry point.

Preflight requires the completed stock-only paired restoration proof and a
checksum-bound `pair-route.json` / `pair-route-evidence.json` qualification. The
route records the exact stock boot templates, unchanged A-default selectors and
temporary handler values. Its evidence identifies the same printer, stock kernel
hashes and hardware tree, and records verified stock one-shot consumption and
power-cycle return. These records must come from the stock controls; they are
not inferred from an image build or a kernel-only candidate boot. Qualification
also specifies a nonempty `required_stock_processes` list of reviewed Linux
process names. Their presence is checked without reading process arguments,
account files or network configuration.

The persisted NAND-root template is pinned separately from the observed eMMC
root. It can name a UBI device while the qualified stock boot uses rootfsA;
the tool preserves that template rather than rewriting it. Preflight also
requires stock USB0 to be in host mode with no attached gadget. The tool reads
the role and never switches it. A changed role after return prevents cleanup
until stock settings are restored.

Paired qualification also requires a unique init entry absent from stock and a
kernel-side inactive-root restriction. A wrong-root handoff must stop before
stock startup can mount the shared overlay. Matching command-line arguments
alone do not establish that isolation.

The backend independently backs up both inactive payloads, stages both and
verifies readback, then checks their complete hashes before arming the one-shot request. Only
`k2_diag_load`, `k2_diag_boot` and `boot_fastboot` may change temporarily. The
normal kernel/rootfs selectors and `nand_root` remain untouched. If a request
was armed but never consumed, `--report` routes it to original stock and retains
both backups until a power cycle consumes it. Restoration never starts while
that request could still load the candidate.

After stock returns, the report checks the candidate's bounded logs and restores
both complete inactive originals and the logical boot environment. All four
payload hashes, layout, idle/zero-target state and required stock services must
pass before backup cleanup. Interrupted cleanup resumes without another payload
write. A peripheral that has not recovered can block cleanup without blocking
safe inactive-payload restoration; identity, geometry, normal-root and idle
guards remain mandatory. Manual recovery fails the overall trial; missing boot evidence is
inconclusive even when restoration succeeds.

The paired report covers kernel/rootfs boot and restoration. Authenticated
physical Wi-Fi SSH and automatic return need separate observed evidence; reboot
intent alone proves neither. On a failed check, bounded logs remain in the
private `private-evidence/<run-id>/` folder for review. The report records the
relative directory. Retries use the same run ID; another trial gets a separate
directory and leaves earlier evidence intact. Log files publish atomically so
an incomplete copy can be retried. The issue ZIP contains only the
concise report, including the acknowledged serial/MAC, and excludes raw logs,
boot-environment snapshots and recovery backups.

## Verifying the official Python runtime

On a development host with `qemu-arm` and `unsquashfs`, supply the official firmware archive and its extracted, unmodified `rootfs` payload:

```sh
python3 tools/kernel-test/host/check-stock-python.py \
  --firmware-image <OFFICIAL_FIRMWARE_IMAGE> \
  --rootfs-image <OFFICIAL_ROOTFS_PAYLOAD> \
  --qemu-arm <QEMU_ARM_BINARY> \
  --output work/stock-python-check
```

The check pins both input SHA-256 values to official K2 Plus 1.1.8.0, extracts a fresh root filesystem, and runs the user-tool tests with stock ARM32 Python. Child runtime checks use the same interpreter. The result records firmware hashes, Python version and pointer width without local file paths. It does not boot firmware or access a printer. The ARM32 block-size ioctl uses the architecture's `sizeof(size_t)` encoding while retaining its 64-bit result buffer; using the host's 64-bit request value fails on stock ARM32.

A supervised development-only [operator stage](../../docs/development/peripheral-diagnostics.md#development-session-with-an-operator) can enable USB-fed Wi-Fi checks and physical touch targets, with a 300-second deadline. The kernel-only path uses a 90-second deadline without USB or network activation. The paired minimal-Linux profile has separate private Wi-Fi/SSH provisioning and return guards. A direct-PC Ethernet setup is not an end-user requirement.

Qualified supervised bundles set `recovery_wait_seconds` to `390` in `release.json`; normal bundles use `180`. The warning and consent receipt record that limit. The kernel attempts return as soon as all checks finish, while retaining the independent 90-second normal or 300-second supervised deadline.

For Plus peripheral diagnostics, select the explicit `build-kernel.py --watchdog-first-restart-probe` option when the validation plan requires watchdog-first normal restart. Review the [reset-method controls and ordering](../../docs/development/watchdog-restart.md#restart-handler-ordering) and [hardware acceptance criteria](../../docs/development/kernel-validation.md#acceptance-criteria). Qualify return for the exact model/profile before enabling a release backend.

## Interrupted setup or reporting

Report retries discard incomplete temporary report/ZIP outputs and preserve the saved trial assessment while restoration is pending. Keep the private state directory and backups intact until restoration is verified.

Transaction journals publish only after the temporary file is complete and
fsynced, followed by an atomic rename and directory sync. Reporting discards
only owned, private incomplete journal files before retrying; it never replaces
an existing committed journal or follows a pending-file symlink.

If the original boot is still running with this run's one-time request armed, reporting verifies the saved normal boot command and routes that request to normal stock startup. Only after the tool confirms that route, reboot or power-cycle, reconnect and run `--report` again to finish restoration. The result is cancelled, not a compatibility pass. An unowned request or unexpected boot environment blocks this path. Validate cancellation separately from a completed candidate boot; it cannot establish compatibility.

## Stock-only paired recovery control

A control package tied to the printer's identity, hardware tree and factory
layout can expose `./kernel-test --qualify-pair-recovery`. Setup-only packages
cannot run this action. The runtime requires every control dependency and its
separate warning to be checksum-listed, plus explicit control qualification.
The package and private state must reside in the approved directory on the
qualified UDISK filesystem.

After ready/idle and zero-target checks, the operator accepts the storage-risk
warning. The tool independently backs up both inactive payloads, stages the
rootfs as different data, and restores both complete originals. It keeps the
printer on stock: no candidate boot, service restart, boot-selector/flag change,
motion or heating command is requested. The idle guard checks both toolhead and
extruder velocity and requests only the status fields it needs.

If interrupted, run `./kernel-test --report` from the same package. Restoration
requires the original machine, layout, protected payloads and boot environment.
An incomplete stage can be restored but cannot qualify recovery. Corrupt backups
or conflicting protected state stop writes and retain the private backups.

A completed control keeps `report.json` and `pair-recovery.json`; inconclusive
controls also produce an issue ZIP containing only the report. Review machine
serial/MAC identifiers before sharing. Cleanup resumes from a durable proof if
interrupted after restoration. A passed storage control proves the tested data
restore path; it does not qualify candidate boot selection, Wi-Fi, reset or
kernel/hardware compatibility.

## Installing a separately obtained bundle

The existing installer also accepts a local ZIP with an explicit expected digest:

```sh
python3 kernel-test-install.py --release <TAG> \
  --archive kernel-test.zip --sha256 <EXPECTED_SHA256>
```

Use `--archive -` to stream the ZIP through stdin. This uses the same size limits,
manifest verification and new-directory reservation as release downloads. It
never replaces an existing run or changes backend qualification. Installation
copies the tool files only; payload writes require the separate guarded action
and its risk acknowledgment.
