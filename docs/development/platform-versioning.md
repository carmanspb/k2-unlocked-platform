# Choose versions and prepare a release

Maintainers choose the version for each artifact and verify the build inputs
before release. The [build identity reference](../architecture/build-versioning.md)
describes how those versions appear on the printer.

## Version files

Use `kernel/VERSION` for the K2 suffix in
`LINUX_VERSION-k2unlocked-KERNEL_VERSION`. Use `platform/VERSION` for the
Alpine userspace release. Firmware release versions belong to the main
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
5. Prepare the release with the boot image, matching modules and kernel
   manifest, and the Platform archive and manifest. Include checksums and the
   qualification scope for those files.

Record run outcomes in the release or PR. Keep machine-specific setup,
credentials, private evidence, and recovery backups outside release assets.

## GitHub Actions builds

All workflows use Ubuntu 26.04 x64. Pull requests run the host tests, branch
coverage report, and Python maintainability check, without building all
artifacts.

| Event | Required work |
| --- | --- |
| Pull request to `develop` | Host verification. |
| Push to `develop` | Host verification and incremental artifact build using the latest successful Platform Services `main` build. |
| Promotion pull request to `main` | Host verification, same-repository `develop` source, and a successful artifact build for the exact PR head. |
| Push to `main` | Host verification and incremental artifact build using the latest published stable Platform Services release. |
| Manual publication | Verify and publish the outputs of a selected successful main build; no rebuild or dependency resolution. |

The optional **Pre-promotion validation** workflow runs on `develop` with the
stable Platform Services dependency. It checks the Developer Boot SquashFS archive,
installs the compatibility bundle into a temporary directory, and runs an ARM
BusyBox arithmetic check under QEMU. It is not a required PR check. Run it
from the Actions tab before promoting if you want these additional checks.
To ignore cached outputs for one component, select a stage in **Rebuild stage**.
Other stages still reuse matching artifacts.

If Platform Services hasn't published a stable release containing the ARMv7
package, stable builds fail. Publish that dependency in its own repository
before promoting. The development artifact channel never substitutes for a
missing stable release.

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

Use `stable` instead of `development` to select the latest published stable
Platform Services release. The generated metadata identifies the exact run
or release, asset, source revision, and package SHA-256. Explicit component
builds that don't select metadata continue to use the checked-in package lock.
The coordinator rejects incompatible or corrupt existing outputs. Move them
aside before rebuilding a stage.

Each Actions build attaches its build index, shared kernel, Alpine and Linux
base, Platform archive, the Developer Boot SquashFS package, diagnostic userspace,
compatibility rootfs, and compatibility bundle for 14 days. The index records
the exact checkout, selected dependency, and original revision and checksums
of each artifact. To print the checkout identity, run:

```sh
python3 platform/build/build-artifacts.py identity
```

Source exports use the version file and the label `exported`.

### Publish a verified main build

1. Confirm that **Main validation** succeeded for the exact `main` revision
   you want to release. Note its Actions run ID.
2. Open **Publish verified main build** in the Actions tab.
3. Select the `main` branch, enter the version from `platform/VERSION`, and
   enter that run ID.
4. Confirm that the resulting tag points to the selected revision, and the
   release contains the kernel, modules, Platform archive, the Developer Boot
   ZIP, and build index. Each Developer Boot ZIP uses the
   [shared firmware package contract](../architecture/firmware-assembly.md#installer-handoff).
   The Platform archive is an assembly input, not a complete firmware release.

The publication workflow checks the run identity, stable dependency provenance,
and artifact checksums. A version with a prerelease suffix is published as a
prerelease. The compatibility bundle remains subject to the
[model-specific qualification procedure](compatibility-build.md) and its
separate publication requirements.

### Roll out the promotion check

After the workflow changes merge into `develop`, confirm a successful
**Develop build** records `platform/develop-build-verified` on the exact
commit. The owner can then apply the
[main promotion ruleset](../../.github/rulesets/main-promotion-checks.json)
while preserving the other branch protections. Do not enable the required
check before a workflow can report it. The optional pre-promotion and
publication workflows become manually dispatchable after they reach the
default branch.
