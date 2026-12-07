# Choose versions and prepare a release

CI calculates the Platform version. Maintainers select major releases and
update the kernel version when its identity changes. The [build identity reference](../architecture/build-versioning.md)
describes how those versions appear on the printer.

## Platform and kernel versions

Use `kernel/VERSION` for the K2 suffix in
`LINUX_VERSION-k2unlocked-KERNEL_VERSION`. Platform CI calculates its next
version from the stable ancestor tags and Conventional Commits using the
shared Git Semantic Version action. The release workflow accepts the calculated
base with an optional candidate suffix such as `-beta.2`. To change the
major version, the owner must select the exact new major, such as `2.0.0`.
Ordinary CI keeps the previous stable version until a major is selected.

During migration, set the repository variable `K2_INITIAL_VERSION` to the
owner-selected numeric version. You can override it with `initial-version`
for one preparation run. The default applies only before a stable baseline
exists. Ordinary builds can use the most recent reachable
Platform tag during this period. Firmware release versions belong to the
main K2 Unlocked project.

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
| Push to `main` | Host verification and incremental artifact build for the reusable Platform and Compatibility Check artifacts. |
| Manual release preparation | Build or reuse artifacts for the requested Platform version, verify them, and create a formatted release draft. |

Before promoting `develop` to `main`, check that it contains the latest
`main` commit. If it does not, open a separate pull request that merges
`main` into `develop`. Merge that pull request using a merge commit, not
squash or rebase, to preserve the shared history. Wait for verification
on the updated `develop` head before merging the promotion.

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

### Prepare a release draft

1. In the Actions tab, open **Prepare Platform Release Draft**.
2. Select `main` and enter the version to release, such as `1.2.3`,
   `1.2.3-alpha.1`, `1.2.3-beta.1`, or `1.2.3-rc.1`. Omit the `v` prefix.
3. Enter optional release highlights. The workflow selects the previous
   published tag on the main history. You can specify a different published
   ancestor tag for the notes.
4. Review the draft's tag, Platform archive, three compatibility check files,
   and generated release notes. Follow the
   [shared release notes policy](https://github.com/carmanspb/k2-unlocked/blob/develop/docs/development/release-notes.md)
   to add highlights and required migration instructions, check the previous
   tag range, and remove irrelevant entries.
5. The owner publishes the verified draft when ready.

The workflow reuses layers with matching inputs and verifies the source
revision, version, and artifact checksums before creating the draft. An alpha,
beta, or RC version produces a GitHub prerelease draft.

The draft contains the following deliverables:

- **Platform archive** — `rootfs.tar` contains the unpacked filesystem tree
  for the firmware assembler.
- **Compatibility check** — `kernel-test.py`, `kernel-test.zip`, and
  `kernel-test.zip.sha256` implement the download and verification flow in
  the [printer owner's guide](../user-guide/kernel-compatibility.md).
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
while preserving the other branch protections. The ruleset restricts promotion to merge commits. Do not enable the required
check before a workflow can report it. **Main PR Checks** reports
`platform/main-promotion-source` as a regular, read-only pull request check.
Apply `skip-changelog` when opening a promotion PR. The optional
pre-promotion and release draft workflows become manually dispatchable after
they reach the default branch.

### Prepare unpublished assets for assembly

Run **Prepare Platform release assets** on `develop` for alpha or beta, or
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
records the artifact ID, ZIP checksum, source commit, and branch. The release
coordinator can download that artifact for dependency review and firmware
assembly before publishing a release.
