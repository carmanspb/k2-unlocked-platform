# Package the K2 kernel compatibility check

Use this guide to verify packaging locally or prepare the compatibility
assets for a release. The [compatibility reference](../compatibility-check/README.md)
explains the check and its recovery boundaries.

The three bundle entry points live in
[build/](../../compatibility-check/build/). They build the generic ARM
userspace, assemble the trial rootfs, and package the downloads.
[Support helpers](../../compatibility-check/support/) are shared with other
builds. The [developer tool index](../../compatibility-check/developer/README.md) lists
standalone diagnostics, audits, VM smoke tests, and asset regeneration.

## Build a local bundle

Build the [shared kernel](kernel-build.md) first and use the same Ubuntu
prerequisites. From the repository root, install the additional tools and
build generic userspace from the pinned BusyBox 1.37.0 source archive.
The userspace builder checks the pinned SHA-256 before extraction.

```sh
sudo apt-get install -y bzip2 ca-certificates wget python3-pil squashfs-tools unzip
mkdir -p work/cache
wget -O work/cache/busybox-1.37.0.tar.bz2 https://busybox.net/downloads/busybox-1.37.0.tar.bz2
python3 compatibility-check/build/build-diagnostic-userspace.py \
  --archive work/cache/busybox-1.37.0.tar.bz2 \
  --output work/compatibility-check/userspace
```

Use a verified cached source archive with `--archive` for an offline build.
Then build the trial filesystem and package the downloads.

```sh
release=$(cat work/kernel/build/include/config/kernel.release)
kernel="kernel/artifacts/$release"
trial=work/compatibility-check/trial-rootfs
python3 compatibility-check/build/build-shared-trial-rootfs.py \
  --kernel "$kernel" \
  --userspace work/compatibility-check/userspace/artifacts \
  --output "$trial"
python3 compatibility-check/build/release-package.py \
  --release local-dev \
  --kernel "$kernel" \
  --trial-rootfs "$trial" \
  --output work/kernel-check
```

Use a fresh output directory. The same bundle supports `--info`,
`--preflight`, and a trial.

## Verify the package

From the repository root, use the kernel release and artifact path from
the build above. Verify the download checksum, compare the embedded image
with the shared kernel selected for firmware assembly, and inspect a
disposable local installation.

```sh
assets=work/kernel-check
(cd "$assets" && sha256sum -c kernel-test.zip.sha256)
unzip -p "$assets/kernel-test.zip" "$release.img" | cmp - "$kernel/$release.img"
test_dir=$(mktemp -d work/compatibility-package.XXXXXX)
sha256=$(cut -d ' ' -f 1 "$assets/kernel-test.zip.sha256")
python3 "$assets/kernel-test.py" --archive "$assets/kernel-test.zip" \
  --sha256 "$sha256" --release local-dev --directory "$test_dir/bundle"
python3 "$assets/kernel-test.py" --directory "$test_dir/bundle" --info
```

These checks run on the development host. `--preflight` needs stock Creality
inputs, and a live trial needs separate hardware verification.

## Compatibility build checklist

- Build the test's static ARMv7 BusyBox with
  [build-diagnostic-userspace.py](../../compatibility-check/build/build-diagnostic-userspace.py)
  and the tracked [BusyBox config](../../compatibility-check/runtime/diagnostic/busybox.config).
  The builder starts from `allnoconfig`, so required features need explicit settings.
  Keep `CONFIG_STATIC=y`, `CONFIG_ASH=y`, `CONFIG_SH_IS_ASH=y`,
  `CONFIG_FEATURE_SH_MATH=y`, and `CONFIG_FEATURE_SH_MATH_BASE=y` for the
  touchscreen probe's hexadecimal bit masks.
- Test the **packaged ARM BusyBox** on ARM or under emulation. Run
  `busybox ash -ec '[ "$((0x2 & 2))" -eq 2 ] && [ "$((0x600000 & 0x600000))" -eq 6291456 ]'`.
  Host BusyBox can have features that the test build omits. A shell built
  without arithmetic can stop after the device-tree checkpoint, before the
  touchscreen and UDISK checks.
- Check that the bundle uses the intended kernel SHA-256 and that the test
  rootfs contains `/sbin/init`, the splash renderer, and the slot evidence
  writer. Verify that the one-time route supplies one `root=` for the inactive
  root partition, `rootfstype=squashfs`, `init=/sbin/init`, `rdinit=/init`,
  and the compatibility and model flags. The shared image also appends
  `init=/sbin/init`: the parser accepts repeated identical init entries and
  rejects conflicting values. Root, filesystem-type, and rdinit checks remain
  strict.
- Verify that the report collects checkpoints from the reserved test slot
  area before recovery and includes `summary.txt`. Confirm that normal
  recovery restores the full partition, including the evidence area.
  Check UDISK with a read-only mount using `noload`. A successful mount
  passes. Verify that the report and results ZIP show the storage check outcome.

## Prepare release assets

Use the exact versioned shared boot image selected for firmware assembly.
Provide the matching check filesystem with `--trial-rootfs`. The
[bundle builder](../../compatibility-check/build/release-package.py)
checks its recorded kernel release and SHA-256. For a local bundle, omit
`--release` to use the resolved Platform tag or pass an explicit identity.
CI records the Compatibility Check input fingerprint in the bundle and can
attach the same verified bytes to later Platform releases.

The builder enables K2 Plus and K2 Pro by default. Use
`--trial-model k2-plus` or `--trial-model k2-pro` to limit a local bundle
to one model. The warning links to the recovery and USB flashing sections
of the owner's guide on `main`. Before staging, the runner
checks the model, boot layout, and stock boot arguments. K2 Pro's physical
trial and return-to-stock verification are pending. The shared test filesystem
contains its startup script, BusyBox, the evidence logger, and the branded
framebuffer stage display. Build it with
`compatibility-check/build/build-shared-trial-rootfs.py --kernel <kernel-dir>
--userspace <generic-userspace-dir> --output <trial-rootfs-dir>`.
The builder uses Pillow to convert `compatibility-check/assets/splash.png` to
RGB and the ARM compiler to build the display renderer. The release packager
requires the splash record from that build. The firmware module archive is
distributed separately.

The checker reserves the final 512 KiB of the inactive test root partition
for startup evidence, outside the read-only SquashFS image. The trial checks
whether UDISK mounts read-only with journal replay disabled. After stock
returns, the reporter reads the slot evidence before restoring the partition
and saves the ZIP on UDISK.

Record physical boot, return-to-stock, and restoration results per model
before publishing a trial-enabled release. The build can produce a local
maintainer bundle before those results exist. See
[hardware validation](kernel-validation.md#model-specific-qualification).

Keep the intermediate trial rootfs and its manifest under `work/`, for
example `work/compatibility-check/trial-rootfs`. With `--kernel` and no
`--output` override, the packager writes the download set to
`compatibility-check/artifacts/compatibility-check-<kernel-release>/`.

The [checker workflow](platform-versioning.md#release-the-compatibility-check) publishes `kernel-test.py`, `kernel-test.zip`,
and `kernel-test.zip.sha256` together. The ZIP includes the trial rootfs and supporting files. The
launcher installs the verified ZIP contents under `bundle/`. The
[printer owner's guide](https://k2unlocked.org/kernel-compatibility.html) covers
running the published check.

## Compatibility test command-line reference

Run `python3 kernel-test.py` from the test folder on stock Creality. With
no flags, the launcher selects the most recently published stable GitHub
`compatibility-vX.Y.Z` release that includes all three assets. Use `--release TAG` to choose an
exact published release, including an alpha or beta. Setup stops when a
bundle is already installed. Use `--info` to inspect that bundle and
`--report` to finish a pending test. Completed checks remove their bundle
automatically; older releases may still require moving a completed bundle aside.

| Launcher flag | Behavior |
| --- | --- |
| `-h`, `--help` | Show usage and exit. |
| `--info` | Show what the installed bundle checks and what it changes. |
| `--preflight` | Verify bundle files and read the factory model, panel selector, and running root slot. Both A and B must have their expected kernel and root filesystem partitions. Full readiness, layout, and default-slot checks run under `--start`. |
| `--start` | Check the running firmware and request acknowledgment. Then back up the inactive slot, stage and verify the test files, and request one test boot. The original slot remains the default. |
| `--report` | Run after returning to stock. Collect evidence, restore and verify the inactive slot, save the results ZIP, and remove the completed bundle. After cleanup, show the saved report without the bundle. |
| `--manual-recovery` | Use with `--report` to record that a manual power cycle was required. |
| `--keep-staged` | Developer use with `--report`. Collect results and clear the temporary boot route while keeping the test files in the inactive slot and retaining its original verified backup. Requires the shared kernel compatibility workflow. |
| `--reuse-staged` | Developer use with `--start`. Verify a completed staged trial and reuse its original backup when staging the next trial. Requires the shared kernel compatibility workflow. |
| `--release TAG` | Install the bundle for an exact release tag. |
| `--archive FILE` | Install from a local ZIP. Use `-` to read it from standard input. Supply `--release` and `--sha256` with it. |
| `--sha256 DIGEST` | Verify the supplied ZIP against this SHA-256 digest. Requires `--archive`. |
| `--repository OWNER/REPO` | Select the GitHub release repository for setup. Defaults to `carmanspb/k2-unlocked-platform`. |
| `--directory PATH` | Set the bundle installation or lookup path. Defaults to `/mnt/UDISK/k2-unlocked/kernel-test/bundle`. Setup requires a destination that does not exist. |

On the printer, tap the five targets in order as they appear. The target
screen stays open for up to five minutes and closes as soon as all five
taps are verified. The report records how many targets registered.
An unregistered attempted tap indicates a touch input failure. Skipped
taps leave touch input inconclusive. The report cannot distinguish those
cases from the count alone, and the optional check does not change the
kernel verdict. Allow up to ten minutes after the restart for stock to return.

Choose one action per invocation. Use release and archive selection flags
during setup. For a developer retry, run `--report --keep-staged` after
returning to stock, then use `--start --reuse-staged` for the next trial.
Run plain `--report` after returning to stock to restore the inactive slot.

### Bundled runner flags

The installed runner, `./bundle/kernel-test`, accepts the same help and
test actions, including their modifiers. It requires an explicit action
and also exposes these maintainer actions.

| Runner action | Behavior |
| --- | --- |
| `--baseline` | Capture a read-only inventory from the running stock firmware. |
| `--verify-baseline` | Capture a second stock inventory and compare it with the saved baseline. |


## Cleanup after reporting

The report saves the tested kernel release in the terminal output, ZIP filename,
`summary.txt`, and `result.json`. After verified restoration, it saves the ZIP,
removes the recovery backups and transaction state, then removes the bundle.
A ZIP is kept for each completed verdict, including a pass. The launcher and
results remain available for repeated `--report` calls; no test is rerun.
The bundle is no longer available for `--start`, so another check requires setup.

A private `.cleanup.json` receipt records the saved report checksum and bundle
file checksums before bundle deletion. The launcher can finish an interrupted
deletion without importing the partially removed bundle. Cleanup checks the
saved restoration result, rejects changed files, symlinks, and unknown entries,
and never recursively deletes the shared test folder. An incomplete recovery
or `--keep-staged` retains the bundle and backups.

The launcher serializes setup and reporting with a lock on the test directory.
New download workspaces contain an ownership marker; a later launcher invocation
removes abandoned marked workspaces while holding that lock. Unmarked staging
folders from older releases are retained because their ownership is unverified.
Older flat bundles also remain outside automatic bundle deletion.

The owner can remove the launcher and saved results using the
[final cleanup command](https://k2unlocked.org/kernel-compatibility.html#optional-remove-the-test-folder)
after a passed check and confirmed restoration. That command removes only the
`kernel-test` folder; the shared parent and firmware installation files remain.
