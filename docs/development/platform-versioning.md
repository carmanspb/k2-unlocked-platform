# Choosing versions and preparing releases

Platform releases contain the kernel, modules and base Linux userspace that the main K2
Unlocked project uses to assemble firmware. You can build these artifacts on a local
Linux machine and attach them to a GitHub release. A GitHub Actions runner is optional.

| Version | Source | Example |
| --- | --- | --- |
| Linux | Upstream source release pinned by the kernel builder | `6.18.66` |
| K2 Unlocked kernel | `kernel/VERSION` | `0.1.0` |
| Platform userspace | `platform/VERSION` | `0.1.0-alpha.1` |
| Firmware | Main K2 Unlocked distribution | Selected by the distribution project |

Application and userspace releases can reuse unchanged kernel artifacts.

## Selecting the next Platform version

The tracked `platform/VERSION` file records the intended Platform userspace release. Its update belongs alongside the source changes for that release, so a reviewer
can assess the version and compatibility impact together.

- Increase the patch number for compatible fixes and dependency updates.
- Increase the minor number for compatible platform features.
- Increase the major number for incompatible storage, provisioning or runtime interfaces.

Before 1.0, incompatible changes increase the minor number and include migration
instructions. Use `beta.1`, `beta.2`, and so on for betas; use `rc.1` for the first
release candidate. The stable version drops the prerelease suffix.

## What appears in `uname -r`?

The release is `<linux-version>-k2unlocked-<kernel-version>`. With Linux
`6.18.66` and `kernel/VERSION` set to `0.1.0`, the release is
`6.18.66-k2unlocked-0.1.0` and the image is
`6.18.66-k2unlocked-0.1.0.img`. Module files belong under
`/lib/modules/6.18.66-k2unlocked-0.1.0/`.

The compatibility bundle includes the exact firmware kernel image and keeps
its filename, release and SHA-256. The bundle name identifies its purpose.
Update `kernel/VERSION` when changing the shipped kernel within a pinned Linux
release. See [kernel builds](kernel-build.md) for the shared build command.

## Preparing a release locally

With version-aware build support in place, the release procedure is:

1. Merge the intended source changes and update the relevant version file.
2. Create the matching `v<platform-version>` source tag and build from a clean
   checkout of it. Keep the toolchain and dependency locks fixed.
3. Build or reuse the shared kernel, matching modules and base userspace.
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
| Shared kernel image | The versioned boot image for K2 Plus and K2 Pro. |
| Kernel support files | Matching modules, resolved configuration and manifest. |
| Compatibility bundle | Stock entry point and checks for the exact shared kernel image. |
| Base userspace bundle | Rootfs TAR and/or filesystem image, dependency inventory and its intended profile/kernel pairing. |
| Release manifest | Platform version, source tag/commit, payload asset names/hashes, kernel releases, models/profiles, build-input digests and verification scope. |
| `SHA256SUMS` | Hashes of distributed files, including the release manifest; not the checksum file itself. |
| License/source material | Notices and corresponding source or other source-delivery material required by distributed dependencies. |

Include the corresponding version in asset names. Keep the compatibility
bundle and Platform userspace available as separate assets.

Only generic build outputs belong in a release. Keep private provisioning, printer
identity, credentials, recovery backups and raw evidence outside it; see the [privacy
policy](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/documentation-privacy.md).
Checksums verify consistency, not an independent publisher signature.

Release notes describe changes, tested combinations, known limitations and installation
requirements. The distribution assembler selects an exact Platform release and checks
its manifest and digests, rather than following `latest`.
