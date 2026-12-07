# Choose versions and prepare a release

Maintainers choose the version for each artifact and verify the build inputs
before release. The [build identity reference](../architecture/build-versioning.md)
describes how those versions appear on the printer.

## Version files

Use `kernel/VERSION` for the K2 suffix in
`LINUX_VERSION-k2unlocked-KERNEL_VERSION`. Use `platform/VERSION` for the
default Alpine userspace version. The release draft workflow uses the version
you enter. Firmware release versions belong to the main
K2 Unlocked project.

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

Source exports use the version file and the label `exported`.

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
while preserving the other branch protections. The ruleset restricts promotion to merge commits and disables strict
up-to-date status checks. Exact develop verification and promotion tree
identity remain required, so an earlier main merge does not force an
unnecessary history-sync PR. Do not enable the required
check before a workflow can report it on the protected heads. The owner
reviews and applies this template; editing the template does not change live
repository protection. **Main PR Checks** reports
`platform/main-promotion-source` as a regular, read-only pull request check.
Apply `skip-changelog` when opening a promotion PR. The optional
pre-promotion and release draft workflows become manually dispatchable after
they reach the default branch.
