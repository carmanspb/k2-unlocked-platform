# Platform and kernel versioning

This contract defines the version metadata and build changes required to replace
fixed kernel suffixes. It does not rename existing artifacts or qualify them for
a different release. The kernel builder and runtime guards must migrate together
before generating images with the new names.

## Version names

Use `k2unlocked` as one word in machine-readable kernel release strings. The
human-readable project name remains K2 Unlocked. Do not include `experimental`
in a kernel release string; record build purpose and qualification separately.

| Build | Example kernel release |
| --- | --- |
| Development | `6.18.66-k2unlocked-dev.42.gabc1234` |
| Beta | `6.18.66-k2unlocked-0.1.0-beta.1` |
| Release candidate | `6.18.66-k2unlocked-0.1.0-rc.1` |
| Stable | `6.18.66-k2unlocked-0.1.0` |
| Test profile | `6.18.66-k2unlocked-0.1.0-test` |

The release numbers above are examples, not an assignment of the first release.
Linux's upstream version and our Platform version are independent. An upstream
kernel update does not dictate the Platform version number. The main K2 Unlocked
firmware release pins a Platform artifact and component releases; application-only
updates need not rename an unchanged kernel.

Use semantic versions for Platform releases:

- Patch: compatible fixes and dependency updates that preserve the platform contract.
- Minor: compatible additions to the platform/runtime contract.
- Major: incompatible changes to storage, provisioning, runtime or component interfaces.

Before 1.0, use minor versions for intentional incompatible changes and document
the migration. Increase prerelease numbers explicitly: `beta.1`, `beta.2`, then
`rc.1`. A stable release drops the prerelease suffix. None of these names alone
establish hardware compatibility or release readiness.

## Version inputs and ownership

Maintain one tracked `VERSION` file for the intended Platform release. Version
changes go through a normal PR. Do not maintain independent release numbers in
kernel configs, rootfs overlays and runtime scripts.

The build interface must accept these inputs:

| Input | Source and rule |
| --- | --- |
| Upstream Linux version/archive digest | Existing reviewed source pins in the kernel builder. |
| Platform version | `VERSION`, including an explicit beta/RC suffix when applicable. |
| Build mode | Development by default; publishing requires explicit release mode. |
| Development build number | Explicit build input; default `0` for local development. A runner may supply its job number. Never infer it from the date or shallow Git history. |
| Source commit | Full clean Platform commit, with a short form in development kernel names. |
| Kernel profile and options | Existing build arguments; recorded in full in the manifest. |
| Toolchain and dependency locks | Pinned build inputs recorded in the manifest. |

`VERSION` and release-mode handling are implementation work under this contract;
the existing builder does not yet consume them. No release number is allocated
by adding this document.

Local development builds use `dev.0.g<commit>` by default. An explicit numbered
build records its number once and reuses it on retries. Keep the retry attempt
separate from artifact identity. A new source commit or changed kernel inputs
requires a distinct kernel build identity; a local rebuild with different inputs
must supply a new number rather than reusing `0`.

Local machines can also produce beta, RC and stable artifacts in release mode.
The source tag and verified build inputs determine that mode, not whether GitHub
Actions ran it. Development artifacts cannot be presented as a tagged Platform
release. Refuse dirty source trees for qualification or publishing rather than
silently naming them after their last commit.

Release mode requires a clean source tree, an exact `v<platform-version>` tag
matching `VERSION`, and the pinned build inputs. The owner authorizes publishing;
creating a tag or choosing a stable-looking version cannot bypass verification.
Published tags and assets must not be overwritten to replace a different build.

## Build and artifact flow

1. Validate the version, build mode, clean source commit and any release tag.
2. Resolve one build-identity record before building the kernel or rootfs.
3. Generate `CONFIG_LOCALVERSION` from that identity. Keep
   `CONFIG_LOCALVERSION_AUTO` disabled so Git state cannot append an unexpected
   suffix. Leave upstream Linux's version fields unchanged.
4. Build the kernel and obtain the actual `make kernelrelease` result. Require
   exact equality with the expected release; reject unsafe characters and names
   exceeding Linux's 64-byte release-field limit. Never truncate identifiers.
5. Package modules under `/lib/modules/<exact-kernel-release>/`. Assemble only
   matching kernel/module/rootfs artifacts and bind them to their full hashes.
6. Generate image version information and diagnostic expectations from the same
   identity record. Preserve the existing source/configuration/hardware guards.
7. Verify the resulting manifest, boot locally and run the applicable checks in
   the [kernel validation procedure](kernel-validation.md). Publish only the
   verified artifacts belonging to the approved source tag.

The manifest must distinguish upstream Linux version, Platform version, build
mode, development number, full source commit, exact kernel release, model,
profile/options, compiler, source/dependency digests and artifact hashes.
Expose `K2_PLATFORM_VERSION` and `BUILD_ID` in generated `/etc/os-release`
without confusing them with Alpine's version. Keep the complete build record in
`/etc/k2-unlocked/build.json` (printer filesystem paths). `uname -r` identifies the kernel; it is not the full firmware version.

Keep build time out of release identifiers. Rebuilding the same identity with
the same pinned inputs must use the same deterministic build environment.
A checksum comparison, rather than matching version labels, establishes whether
artifacts are byte-identical.

## Local builds and GitHub release attachments

Local Linux builds are the primary preparation path. GitHub hosts the source tag,
release notes and verified release attachments; a GitHub Actions runner is not a
prerequisite. The same pinned build scripts and inputs must work locally and on
an optional hosted or self-hosted runner.

Release preparation follows this sequence:

1. Choose the Platform version through a PR and merge the intended source changes.
   Define the model/profile artifact set and its required verification before building.
2. With owner authorization, create the exact `v<platform-version>` source tag.
   Build from a clean checkout of that tag. A tag alone does not publish a release.
3. Build the selected kernels and matching modules, then the base userspace and
   source-bound images. Keep private provisioning and printer data out of this run.
4. Run the required host, artifact and local boot checks. Record the exact artifact
   hashes and distinguish software checks from model-specific physical evidence.
5. Create a draft GitHub release for the same tag and attach only the verified
   generic artifacts. Upload the existing build outputs; do not rebuild during upload.
6. Download the attached assets and compare them with the checksum list and local
   verified manifest. Publish only after the owner approves the release scope.
   Mark beta/RC releases as prereleases.

Attach a declared set of assets rather than a copy of the build directory:

| Attachment | Contents |
| --- | --- |
| Model/profile kernel bundle | Kernel, matching modules, model-specific DTB, applicable wrapped image, resolved configuration and manifest. |
| Base userspace bundle | Rootfs TAR and/or filesystem image, dependency inventory and manifest identifying the intended profile and kernel/module pairing. |
| Release manifest | Platform version, source tag/commit, asset names/hashes, kernel releases, models/profiles, toolchain/lock digests and verification scope. |
| `SHA256SUMS` | Hash of every distributed artifact, including the release manifest; exclude the checksum file itself. |
| License/source material | Required notices and corresponding source or source-delivery material for distributed dependencies. |

Use asset names containing the Platform version and relevant model/profile, for
example `k2unlocked-platform-0.1.0-k2-plus-standard-kernel.tar.zst`. Match the
extension to the actual archive format. Model-independent userspace need not be
duplicated, but its manifest must identify compatible inputs. Generic trial
assets remain separate from the production base profile.

Release notes state changes, tested combinations, known limits and installation
requirements. A successful build does not authorize a user-facing trial backend,
prove Pro compatibility or qualify the finished distribution. Do not use release
names or asset upload as substitutes for those checks.

Do not upload private development images, identity-bearing firmware/NVRAM,
credentials, SSH host keys, raw logs, local paths, caches or recovery backups.
Source and license obligations still apply to generic bundles. Checksums verify
consistency; they are not an independent publisher signature.

The main K2 Unlocked assembler selects an exact Platform release and verifies its
manifest and asset digests. It must not resolve `latest` as a reproducible input.
Updating application components does not require rebuilding an unchanged Platform
artifact; changes to their platform dependencies do require a new compatible
Platform artifact.

## Profile and model identity

The standard image uses no test suffix. A test image must have a distinct kernel
release. `-test` is sufficient only when one test kernel configuration is built
for that identity. If several test configurations are shipped, append a short,
recorded configuration discriminator, such as `-test.a1b2c3d4`. Include the full
configuration digest in the manifest and reject discriminator collisions.

Different compiled kernel configurations must not share a module release merely
because they use the same upstream source and Platform version. Changing a
published configuration requires a new build/release identity.

Plus and Pro may share the standard kernel/module release when their kernel
inputs are identical. Retain separate model/DTB manifests and model checks.
Matching `uname` strings do not make their device trees interchangeable.

## Migration requirements

Apply this as one coordinated change:

- Add version validation and identity generation to the build entry points.
- Replace fixed `LOCALVERSION` values and validate the resulting kernel release.
- Bind module packaging, rootfs assembly and image metadata to the exact build.
- Generate exact runtime expectations for init, networking, hardware checks,
  logging/return tools and the paired backend. Do not replace their fixed guards
  with a permissive `k2unlocked` prefix check.
- Update fixtures and negative tests for mismatched releases, modules, profiles,
  tags, dirty sources, malformed versions and overlong names.
- Rebuild matching kernels/modules and both applicable userspace profiles; run
  host regressions, artifact audits and local ARM VM checks.

Preserve older artifacts as separate comparison/recovery inputs. Do not relabel
old images, move old modules into a newly named directory, edit old manifests or
reuse hardware qualification for a different candidate. A printer trial remains
a separately authorized step.
