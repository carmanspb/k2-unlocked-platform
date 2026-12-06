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
| Push to `develop` | Host verification and incremental artifact build using the latest successful Platform Services `main` build. |
| Promotion pull request to `main` | Host verification, same-repository `develop` source, and a successful artifact build for the exact PR head. |
| Push to `main` | Host verification and incremental artifact build using the latest eligible published Platform Services release. |
| Manual release preparation | Build or reuse artifacts for the requested Platform version, verify them, and create a formatted release draft. |

The optional **Pre-Promotion Verification for Main** workflow runs on `develop` with the
published Platform Services dependency selected for the Platform version. It checks both Developer Boot archives,
installs the compatibility bundle into a temporary directory, and runs an ARM
BusyBox arithmetic check under QEMU. It is not a required PR check. Run it
from the Actions tab before promoting if you want these additional checks.
To ignore cached outputs for one component, select a stage in **Rebuild stage**.
Other stages still reuse matching artifacts.

Platform release builds use published Platform Services packages:

| Platform version | Eligible Services releases |
| --- | --- |
| Alpha, beta, or release candidate | Published prerelease and stable releases. |
| Stable | Published stable releases only. |

The resolver selects the most recently published eligible release once,
verifies its ARMv7 asset digest, and records the release tag, revision,
release and asset IDs, and package SHA-256. Drafts are never eligible.
If no eligible release exists, the build fails; it does not fall back to a
development artifact.

### Reuse artifacts locally

The [build coordinator](../../platform/build/build-artifacts.py) invokes
the same component builders locally and in Actions. It tracks the relevant
source files, host architecture and OS, stage recipe revisions, selected
Platform Services package digest, and parent output checksums. A matching
receipt permits reuse. Changing the Platform Services package invalidates
Platform and dependent Developer Boot artifacts, not the shared kernel or
Linux base.

The coordinator expects to run from the repository root and uses the local
build prerequisites in the [kernel](kernel-build.md) and
[Alpine](alpine-base.md) guides. In a fresh build workspace, authenticate
GitHub CLI for read-only dependency access, resolve the dependency, and
build all stages:

```sh
python3 platform/build/build-artifacts.py resolve-services development
export K2_PLATFORM_SERVICES_METADATA=work/ci/platform-services/resolved.json
python3 platform/build/build-artifacts.py all
python3 platform/build/build-artifacts.py bundle work/ci/export
```

Use `release` instead of `development` to select the latest eligible published
Platform Services release for the effective Platform version. The generated
metadata identifies the exact run
or release, asset, source revision, and package SHA-256. Explicit component
builds that don't select metadata continue to use the checked-in package lock.
The coordinator rejects incompatible or corrupt existing outputs. Move them
aside before rebuilding a stage.

Each Actions build attaches its build index, shared kernel, Alpine and Linux
base, Platform archive, both Developer Boot variants, diagnostic userspace,
compatibility rootfs, and compatibility bundle for 14 days. The index records
the exact checkout, selected dependency, and original revision and checksums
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

The workflow selects the latest eligible Platform Services release for the
entered version. A stable version uses stable Services. An alpha, beta, or RC
version can also use a Services prerelease and produces a GitHub prerelease
draft. The build reuses cached layers with matching inputs. Before creating
the draft, the workflow verifies the revision, version, dependency provenance,
and artifact checksums. The
[release categories](../../.github/release.yml),
[template](../../.github/release-notes-template.md), and renderer match the
Platform Services release format.

The draft contains two deliverables:

- **Platform archive** — `rootfs.tar` contains the unpacked filesystem tree
  for the firmware assembler.
- **Compatibility check** — `kernel-test.py`, `kernel-test.zip`, and
  `kernel-test.zip.sha256` implement the download and verification flow in
  the [printer owner's guide](../user-guide/kernel-compatibility.md).
  The ZIP includes the check scripts, matching boot image, test rootfs,
  and stock boot template.

Standalone kernel files, Developer Boot ZIPs, and build provenance stay in
the Actions artifacts. Before publishing the compatibility check, complete the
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
