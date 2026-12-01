# Choosing versions and preparing releases

Platform releases contain the kernel, modules and base Linux userspace that the main K2
Unlocked project uses to assemble firmware. You can build these artifacts on a local
Linux machine and attach them to a GitHub release. A GitHub Actions runner is optional.

The version-aware build interface described here is a design for implementation. The
current builders still use fixed kernel suffixes and do not read `VERSION`. For the
available build commands, see [kernel builds](kernel-build.md) and [Alpine base
builds](alpine-base.md). The technical design is in [build version
identity](../architecture/build-versioning.md).

## Which version are you choosing?

There are three separate versions:

| Version | Meaning | Example |
| --- | --- | --- |
| Linux | The upstream kernel source release. | `6.18.66` |
| Platform | Our kernel, base userspace and runtime interface release. | `0.1.0` |
| Firmware | The main K2 Unlocked distribution, including application components and configuration. | Selected by the distribution project. |

An application-only firmware update can reuse an unchanged Platform release. A changed
platform dependency or runtime interface needs a compatible Platform release. The
examples here do not allocate a first release number.

## Selecting the next Platform version

In the version-aware design, one tracked `VERSION` file records the intended Platform
release. Its update belongs alongside the source changes for that release, so a reviewer
can assess the version and compatibility impact together.

- Increase the patch number for compatible fixes and dependency updates.
- Increase the minor number for compatible platform features.
- Increase the major number for incompatible storage, provisioning or runtime interfaces.

Before 1.0, incompatible changes increase the minor number and include migration
instructions. Use `beta.1`, `beta.2`, and so on for betas; use `rc.1` for the first
release candidate. The stable version drops the prerelease suffix.

## What appears in `uname -r`?

Kernel releases use `k2unlocked` as one word. The display name remains K2 Unlocked.

| Build | Example kernel release |
| --- | --- |
| Local development | `6.18.66-k2unlocked-dev.0.gabc1234` |
| Numbered development | `6.18.66-k2unlocked-dev.42.gabc1234` |
| Beta | `6.18.66-k2unlocked-0.1.0-beta.1` |
| Release candidate | `6.18.66-k2unlocked-0.1.0-rc.1` |
| Stable | `6.18.66-k2unlocked-0.1.0` |
| Test profile | `6.18.66-k2unlocked-0.1.0-test` |

`dev.0` identifies a local development build; the `g` field identifies its source
commit. An explicitly numbered build keeps the same number on retries. If you change
kernel inputs without changing the source commit, choose a new build number instead of
reusing `0`.

Local builds can produce beta, RC and stable artifacts too. Release builds use a clean
source tree and an exact `v<platform-version>` tag matching `VERSION`. Whether the build
runs locally or on a runner does not change its release type.

A test configuration needs a different kernel release from the standard image. When
several test configurations share a Platform version, their names also include a
configuration discriminator, such as `-test.a1b2c3d4`.

The name determines `/lib/modules/<kernel-release>/` on the printer. Renaming a kernel
therefore requires rebuilding its matching modules and image metadata. A version label
alone does not establish compatibility or hardware qualification.

## Preparing a release locally

With version-aware build support in place, the release procedure is:

1. Merge the intended source changes and `VERSION` update. Choose the models and
   profiles to include, along with their verification requirements.
2. Create the matching `v<platform-version>` source tag and build from a clean
   checkout of it. Keep the toolchain and dependency locks fixed.
3. Build the selected kernels, matching modules, base userspace and image formats.
   Run the applicable [hardware validation procedure](kernel-validation.md),
   including host and local boot checks. Record physical tests separately.
4. Prepare the generic release files listed below, their manifests and checksums.
5. Create a draft GitHub release for the source tag and upload those exact files.
   Rebuilding during upload would produce a different set from the one verified.
6. Download the attachments and compare their hashes with the local manifest and
   `SHA256SUMS`. Complete release review before publishing. Mark beta and RC
   releases as prereleases.

Keep published tags and attachments immutable. Corrections that change a build receive a
new version. The [contribution policy](../../CONTRIBUTING.md) covers review and
repository workflow.

## What to attach

| Attachment | Contents |
| --- | --- |
| Model/profile kernel bundle | Kernel, matching modules, model-specific DTB, applicable wrapped image, resolved configuration and manifest. |
| Base userspace bundle | Rootfs TAR and/or filesystem image, dependency inventory and its intended profile/kernel pairing. |
| Release manifest | Platform version, source tag/commit, payload asset names/hashes, kernel releases, models/profiles, build-input digests and verification scope. |
| `SHA256SUMS` | Hashes of distributed files, including the release manifest; not the checksum file itself. |
| License/source material | Notices and corresponding source or other source-delivery material required by distributed dependencies. |

Include the Platform version and relevant model/profile in asset names, for example
`k2unlocked-platform-0.1.0-k2-plus-standard-kernel.tar.zst`. Use the actual archive
format's extension. Model-independent userspace can be shared when its manifest
identifies compatible inputs. Keep generic trial and production-base artifacts separate.

Only generic build outputs belong in a release. Keep private provisioning, printer
identity, credentials, recovery backups and raw evidence outside it; see the [privacy
policy](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/documentation-privacy.md).
Checksums verify consistency, not an independent publisher signature.

Release notes describe changes, tested combinations, known limitations and installation
requirements. The distribution assembler selects an exact Platform release and checks
its manifest and digests, rather than following `latest`.
