# Choose versions and prepare a release

CI calculates the Platform, kernel and Compatibility Check versions. Maintainers approve major Platform releases. The [build identity reference](../architecture/build-versioning.md)
describes how those versions appear on the printer.

## Platform and kernel versions

The calculated kernel version supplies the K2 suffix in
`LINUX_VERSION-k2unlocked-KERNEL_VERSION`. Platform CI calculates its next
version from the latest reachable release, including alpha or beta. Only
changes to the Alpine base archive or production kernel advance the
automatic Platform version. A patch to Alpine within the same series or
a production kernel change increments the Platform patch once. A change
of Alpine series (3.25 to 3.26 or 4.0) takes precedence and proposes
the next Platform major. Commit labels do not set the Platform increment.
Release preparation reads verified draft manifests and passes the previous
Platform version and calculated base to the read-only artifact build. The
build checks the requested version against that calculation. Standalone
builds calculate versions from their own checkout.

The release workflow accepts the calculated
base with an optional candidate suffix such as `-beta.2`. To change the
major version, the owner must select the exact new major, such as `2.0.0`.
Ordinary CI keeps the previous stable version until a major is selected.
The owner can select a new major even when the calculated bump is a patch. Preparation recovers an approved major from a verified prior full
Platform release or draft manifest, including before the first stable tag.
That plan carries across alpha, beta, and stable candidates without repeating
the override. After the new stable tag exists, automatic versioning resumes
from that baseline.

The [version selector](../../.github/scripts/platform-release-baseline.py)
reads the Alpine version from the minirootfs filename in
[`alpine.lock.json`](../../platform/rootfs/profiles/system/alpine.lock.json).
A package list change alone keeps the same base. A different archive
digest for the same version stops preparation. Kernel inputs cover the
kernel builder, production configuration, patches, drivers, device trees
and shared boot image. CI helpers, documentation, tests, installer scripts
and Compatibility Check changes leave the Platform version unchanged.
Deliver compatible application and service changes through the APK feed.

During migration, set repository variables `K2_INITIAL_PLATFORM_VERSION`,
`K2_INITIAL_KERNEL_VERSION`, and `K2_INITIAL_COMPATIBILITY_VERSION` to the owner-selected numeric versions. You can override it with `initial-version`
for one preparation run. The default applies only before the first release. The kernel calculator uses
the highest kernel version in verified Platform release manifests reachable from
the selected source. When releases share a kernel version, it uses the newest
source in that history to calculate subsequent changes. Compatibility Check
keeps its independent version calculation. Firmware release versions belong
to the main K2 Unlocked project.

To correct a reused kernel version, set the Platform repository variable
`K2_MINIMUM_KERNEL_VERSION` to the approved version. Once a Platform release
records the new kernel version in its manifest, the variable can be removed.

The module archive belongs to the exact kernel release used by firmware assembly.

## Prepare the artifacts

1. Select the source revisions and pinned toolchain.
2. Build the [shared kernel](kernel-build.md) and the [Platform archive](alpine-base.md).
   The Alpine builder accepts `--build-mode candidate` for a versioned local
   build. Both candidate and release modes require a clean checkout.
   Release mode also checks that the corresponding tag points at HEAD.
3. Compare the kernel SHA-256 with the firmware assembly input.
4. Build and verify the [compatibility bundle](compatibility-build.md) when
   releasing the K2 kernel compatibility check.
5. Prepare the Platform root filesystem archive for assembly and the complete
   compatibility download set. Record the compatibility qualification scope.

Record run outcomes in the release or PR. Keep machine-specific setup,
credentials, private evidence, and recovery backups outside release assets.

## GitHub Actions builds

All workflows use Ubuntu 26.04 x64. **Develop PR Checks** runs the host tests,
branch coverage report, and Python maintainability check for pull requests,
including promotion PRs to `main`. **Main PR Checks** checks the promotion
source. The promotion ruleset also requires a successful develop build for
the exact PR head.

| Event | Required work |
| --- | --- |
| Pull request to `develop` | Host verification. |
| Push to `develop` | Host verification and incremental artifact build for the reusable Platform and Compatibility Check artifacts. |
| Promotion pull request to `main` | Host verification, same-repository `develop` source, and a successful artifact build for the exact PR head. |
| Push to `main` | Promote already verified preparation; no duplicate Platform artifact build. |
| Coordinated release preparation | Prepare verified candidate assets; the distribution finalizer publishes after assembly and approved stable promotion. |

Promote the verified `develop` head to `main` with a same-repository merge
PR. The shared branch policy checks the source branch. The required
`platform/main-promotion-source` check verifies that the synthetic promotion
merge has exactly the expected parents and the same complete tree as develop.
Routine promotions preserve source history without a reverse history merge.
If main contains a real source change absent from develop, reconcile that
change and validate develop before promoting again.

The optional **Pre-Promotion Verification for Main** workflow installs
the compatibility bundle in a temporary directory and runs an ARM BusyBox
arithmetic check under QEMU. You can select **Rebuild stage** to rebuild one
component and reuse matching outputs from the other stages.

### Reuse artifacts locally

The [build coordinator](../../platform/build/build-artifacts.py) invokes
the same component builders locally and in Actions. It tracks the relevant
source files, host architecture and OS, stage recipe revisions, and parent
output checksums. Run it from the repository root with the prerequisites in
the [kernel](kernel-build.md) and [Alpine](alpine-base.md) guides.

```sh
python3 platform/build/build-artifacts.py all
python3 platform/build/build-artifacts.py bundle work/ci/export
```

The coordinator rejects incompatible or corrupt existing outputs. Move them
aside before rebuilding a stage.

Each Actions build attaches its build index, shared kernel, Alpine and Linux
base, Platform archive, diagnostic userspace,
compatibility rootfs, and compatibility bundle for 14 days. The index records
the exact checkout and the original revision and checksums
of each artifact. To print the checkout identity, run:

```sh
python3 platform/build/build-artifacts.py identity
```

For a local build at a specific version or a source export, set
`K2_PLATFORM_RELEASE_VERSION` to the full version without the leading `v`.
A Git checkout defaults to the nearest reachable Platform tag. A source export
records the build label `exported`.

### Publish the assembled Platform

The distribution's [coordinated finalizer](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/release-finalization.md)
is the routine publisher after successful assembly and approved stable promotion.
Platform tag pushes, release events, and main pushes do not trigger another build.
Keep **01 Prepare release assets** with `force-rebuild` for diagnostics;
**Develop Build & Verification** and PR verification still run as CI.

After the dependency approval and distribution assembly, the coordinator calls
**Publish assembled Platform release** with the approved Platform artifact descriptor
and the successful distribution assembly run ID. For alpha and beta the
assembly commit must be present on distribution `develop`. Stable releases
require the approved same-repository develop-to-main promotion. The shared
assembly gate permits only documentation changes after assembly and verifies
the exact signed feed bundle and selected Platform root filesystem.

The publisher checks the exact prepared ZIP against the assembly's recorded
candidate selection and compares the rootfs, kernel, and tools with the
verified assembly inputs. It attaches the prepared assets and shared
categorized release notes. Alpha and beta remain drafts. A stable release
becomes public after the uploaded assets match their checksums.

For a standalone retry, run **Publish assembled Platform release** on the
Platform branch used for that channel. Supply the same preparation descriptor
and distribution assembly run ID. The workflow can resume missing uploads for
the same verified candidate. Configure `K2_RELEASE_APP_ID` as a repository
variable and `K2_RELEASE_APP_PRIVATE_KEY` as a secret during initial setup.
Standalone verification needs contents, Actions artifact, and promotion PR
read access in Platform, distribution, and Package Feed. The publication token needs Platform contents write and pull
request read access for release notes.

The release includes these files.

- **Platform archive** — `rootfs.tar` contains the unpacked filesystem tree
  for the firmware assembler.
- **Compatibility check** — `kernel-test.py`, `kernel-test.zip`, and
  `kernel-test.zip.sha256` implement the download and verification flow in
  the [printer owner's guide](https://k2unlocked.org/kernel-compatibility.html).
  The ZIP includes the check scripts, matching boot image, test rootfs,
  and stock boot template.

- **Firmware assembly inputs** — kernel-bundle.tar contains the shared kernel
  manifest, boot image and modules; platform-tools.tar contains the matching
  packer and installer sources. distribution-assets.json records their
  SHA-256 digests, the Platform rootfs digest and the exact source revision.

Detailed build provenance stays in the Actions artifacts.
Build [Developer Boot](alpine-base.md#build-developer-boot) locally for hardware trials. Before publishing the compatibility check, complete the
[model-specific qualification procedure](compatibility-build.md).

### Roll out the promotion check

After the workflow changes merge into `develop`, confirm a successful
**Develop Build & Verification** records `platform/develop-build-verified` on the exact
commit. The owner can then apply the
[main promotion ruleset](../../.github/rulesets/main-promotion-checks.json)
while preserving the other branch protections. The ruleset restricts promotion to merge commits and disables strict
up-to-date status checks. Exact develop verification and promotion tree
identity remain required, so an earlier main merge does not force an
unnecessary history-sync PR. Do not enable the required
check before a workflow can report it on the protected heads. The owner
reviews and applies this template; editing the template does not change live
repository protection. **Main PR Checks** reports
`platform/main-promotion-source` as a regular, read-only pull request check.
Apply `skip-changelog` when opening a promotion PR. The optional pre-promotion and preparation workflows become manually dispatchable after they reach the default branch.

### Prepare unpublished assets for assembly

Run **01 Prepare release assets** on `develop` for alpha or beta, or
`main` for stable. Choose the channel. Configure the initial migration
version or select the owner-approved version when advancing the major.
For troubleshooting, enable `force-rebuild` to rebuild all layers without
restoring download, wheelhouse, layer, or released-artifact caches. The
default reuses verified artifacts when their inputs match.
The shared release actions calculate the version and candidate sequence.
The short version-selection job needs push access to list unpublished drafts,
including drafts without tags. It reads existing versions. The separate
build and verification job uses read-only repository permissions.
The coordinator may pass its expected version and commit. A mismatch stops
preparation so the coordinator can refresh its plan.

The successful run attaches `platform-release-assets` for 14 days. It contains
the same verified root filesystem, kernel, assembly tools, Compatibility Check,
and distribution manifest used for Platform release packaging. The run summary
records the artifact ID, ZIP checksum, canonical source commit, workflow
commit, and branch. Stable preparation builds the byte-identical promoted
develop source while the workflow executes on main. The canonical stable tag
uses that source, preserving the develop version baseline without an extra tag. The release
coordinator can download that artifact for dependency review and firmware
assembly before publishing a release.

### Release the Compatibility Check

The **Release Compatibility Check** workflow uses the latest published stable
Platform kernel. It verifies the archive and every extracted file against
the Platform manifest. It never builds a kernel from unpublished changes.
A stable full firmware release runs this workflow after Platform publication,
including when the firmware reuses a previous Platform. The selected Platform
tag must match the latest stable release.

Use a manual run without publication to test a branch. On main, select
**Publish verified assets from main** for a standalone release. The workflow
compares checker sources and released kernel files with the prior receipt.
Unchanged inputs reuse the existing release. Changed inputs use the component
version calculation and advance past existing internal tags. Only this workflow
publishes new stable `compatibility-vX.Y.Z` tags.

Platform archives retain their embedded diagnostic snapshots for layer reuse.
The public launcher reads the dedicated release. Publish the first checker
immediately after promoting the launcher to main. Automatic installation is
unavailable until that publication succeeds. For recovery, select a known
good tag with `--release` or publish a corrected checker. Keep prior releases intact.

### Retain an unchanged Platform release

Preparation checks the newest verified release or draft in the selected
channel before allocating another version. If the Alpine base and kernel are
unchanged, it retains that version and copies the original root filesystem,
kernel, tools, and Compatibility Check bytes. It verifies the prior tag,
manifest source, complete asset inventory, and all checksums. This keeps
the exact root filesystem already approved by the feed. Tools and helper
changes in a newer checkout do not replace any published Platform asset.

The version-selection job performs privileged draft lookup and preserves the
verified files as an internal artifact. A separate read-only job attaches the
standard `platform-release-assets` ZIP. Its distribution manifest records
`release_required=false`, the selected source, and the original release and
payload provenance. Publication skips tags and releases for that decision.
This also retains alpha or beta identities before the first stable tag.

A stable draft reserves its version even after withdrawal. A tag without
a verified release also reserves its version. Resume the original
finalization for an interrupted publication. For a replacement, merge
the corrected Platform inputs and prepare the next calculated version.
The root filesystem builder accepts an unversioned Linux base or a base
stamped for the selected version. It rejects conflicting version stamps.

`force-rebuild` still rebuilds the selected version for troubleshooting. It
does not turn unchanged inputs into another release. Every forced unchanged
output must match the retained rootfs, kernel, tools, Compatibility Check, and
complete asset inventory before the standard candidate is uploaded. A mismatch
fails the workflow and preserves only a separate `platform-rebuild-diagnostics`
artifact for troubleshooting. Matching outputs retain the original manifest
and qualification provenance. Fresh changed builds
record `release_required=true` and follow the assembly approval gate.
