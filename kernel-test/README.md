# Kernel compatibility check

`kernel-test` is the stock-firmware entry point for checking a candidate kernel without a USB connection. Download and unpack a complete release bundle once; `--start` and `--report` verify local files and do not download dependencies.

## Initial setup

The runtime uses Python 3.9 or newer with `ssl`, `urllib` and `zipfile`. Official K2 Plus 1.1.8.0 contains ARM32 Python 3.9.12. The user-tool tests run with that interpreter and its standard library extracted from the hash-verified official image, independently of the Python installed on a development printer. ZIP compression/readback and runtime imports passed. Other firmware/model combinations require their own stock-runtime validation.

For a published release, replace `<RELEASE_TAG>` below with its exact tag. These are commands run over SSH **on the printer**:

```sh
RELEASE='<RELEASE_TAG>'
python3 -c 'import sys,urllib.parse,urllib.request; exec(compile(urllib.request.urlopen("https://github.com/carmanspb/k2-unlocked-platform/releases/download/"+urllib.parse.quote(sys.argv[2],safe="")+"/kernel-test-install.py",timeout=60).read(131072),"kernel-test-install.py","exec"))' --release "$RELEASE"
```

The first command sets the release tag; the second loads its installer into memory using Python HTTPS support. It needs neither `wget` nor `curl` and leaves no temporary installer file. Only use a release source you trust.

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

A trial uses one batched set of compatible checks. Normal operation needs no USB connection. If stock SSH has not returned within the displayed limit (3 minutes normally; 6 minutes 30 seconds for the supervised development stage), the user power-cycles the printer, reconnects and runs `--report --manual-recovery`. This records the fallback and makes the overall workflow fail even if the kernel checks passed; it produces an issue ZIP.

The consent receipt records full serial number, MAC address, kernel/build, release, UTC acceptance time, warning version/hash and the typed acknowledgment. The report and issue ZIP retain the machine identifiers and warn users before sharing them. No Wi-Fi passwords, Creality account details/tokens, SSH credentials or other personal account information may be collected. Do not copy account files, raw configuration dumps or private recovery backups into a report archive.

## Preparing setup assets

From the repository root:

```sh
python3 kernel-test/release-package.py --release '<RELEASE_TAG>' --output work/kernel-test-release
```

This creates `kernel-test-install.py`, `kernel-test.zip` and `kernel-test.zip.sha256`. It does not publish them or include a kernel image. A qualified release pipeline must add its reviewed workflow and complete generic payload, list every distributed file in `release.json`, set `workflow_qualified` only after qualification, and supply `recovery_url`. Private identity-bearing development images are not release payloads.

Low-level kernel diagnostic assets live in [`tools/diagnostic`](../tools/diagnostic/). Build and hardware qualification details remain in the [diagnostic guide](../docs/diagnostic-image.md).

## Development backend and automatic return

`workflow.py` implements the guarded development backend. It is excluded from setup-only release bundles. Its initial hardware scope is the previously tested K2 Plus configuration with A as the original/default slot; other active-slot arrangements are blocked. Supporting either original slot requires separate qualification, not swapping partition names in a release manifest.

A private development bundle pins the stock hardware-tree hash, original kernel hashes, identity, slot geometry and selectors, and includes the same printer's private wireless inputs. It is not distributable. Local package checks cover the backend, qualification data, slot-log reader and candidate image before execution. A nonblocking lock prevents concurrent trial/report operations.

With `--kernel-test`, the candidate uses two independent CRC-checked checkpoints in the explicitly marked inactive B tail: early startup and the final inventory. Other partitions are protected read-only. Shared userdata is not mounted and USB logging is not started. As soon as its checks finish, or at the independent 90-second deadline, it attempts to commit bounded final evidence, protects the log partition, and invokes `reboot -f`; the log-write attempt has its own 20-second timeout. This performs a kernel restart, not a physical power cycle. A hang before the timer starts, a kernel crash or an unsupported restart mechanism can still require manual recovery. See [recovery steps](../docs/kernel-test-recovery.md).

The report requires both checkpoints, the expected kernel, completed checks, required device/sample markers, a new original-firmware boot, unchanged protected kernel bytes and verified restoration. Missing evidence is inconclusive; an observed kernel fault or unexpected protected-byte change fails. Saved reboot intent and a later stock boot do not by themselves prove whether return was automatic or followed a manual power cycle.

## Verifying the official Python runtime

On a development host with `qemu-arm` and `unsquashfs`, supply the official firmware archive and its extracted, unmodified `rootfs` payload:

```sh
python3 scripts/check-stock-python.py \
  --firmware-image <OFFICIAL_FIRMWARE_IMAGE> \
  --rootfs-image <OFFICIAL_ROOTFS_PAYLOAD> \
  --qemu-arm <QEMU_ARM_BINARY> \
  --output work/stock-python-check
```

The check pins both input SHA-256 values to official K2 Plus 1.1.8.0, extracts a fresh root filesystem, and runs the user-tool tests with stock ARM32 Python. Child runtime checks use the same interpreter. The result records firmware hashes, Python version and pointer width without local file paths. It does not boot firmware or access a printer. The ARM32 block-size ioctl uses the architecture's `sizeof(size_t)` encoding while retaining its 64-bit result buffer; using the host's 64-bit request value fails on stock ARM32.

A supervised development-only [operator stage](../docs/peripheral-diagnostics.md#development-session-with-an-operator) can enable USB-fed Wi-Fi checks and physical touch targets, with a 300-second deadline. Normal user bundles retain the 90-second, no-USB/no-network-activation path. A direct-PC Ethernet setup is not an end-user requirement.

Qualified supervised bundles set `recovery_wait_seconds` to `390` in `release.json`; normal bundles use `180`. The warning and consent receipt record that limit. The kernel attempts return as soon as all checks finish, while retaining the independent 90-second normal or 300-second supervised deadline.

For the tested Plus peripheral diagnostic profile, normal return is qualified with the explicit `build-kernel.py --watchdog-first-restart-probe` option. See the [reset-method controls and ordering](../docs/watchdog-restart.md#restart-handler-ordering) and [hardware scope](../docs/kernel-validation.md#watchdog-first-normal-restart). Setup-only bundles remain unchanged; this qualification does not extend to other models or the standard firmware profile.

## Interrupted setup or reporting

Report retries discard incomplete temporary report/ZIP outputs and preserve the saved trial assessment while restoration is pending. Keep the private state directory and backups intact until restoration is verified.

If the original boot is still running with this run's one-time request armed, reporting verifies the saved normal boot command and routes that request to normal stock startup. Only after the tool confirms that route, reboot or power-cycle, reconnect and run `--report` again to finish restoration. The result is cancelled, not a compatibility pass. An unowned request or unexpected boot environment blocks this path. This cancellation path has offline regression coverage; live cancellation needs separate qualification.
