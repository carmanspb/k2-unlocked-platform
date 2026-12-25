# K2 Unlocked Platform agent instructions

Platform is part of K2 Unlocked. Follow the [main AGENTS.md](https://github.com/carmanspb/k2-unlocked/blob/main/AGENTS.md). Prefer `../k2-unlocked/AGENTS.md` after verifying that the sibling's Git remote identifies `carmanspb/k2-unlocked`. Use GitHub if the local file is unavailable. Report when neither source is accessible.

## Platform-specific rules

- Keep the kernel, device trees, root filesystem, OS builds, and boot integration here. Distribution assembly and approved OTA releases belong to K2 Unlocked. Check the [platform layout](docs/architecture/repository-layout.md) for source placement and installed-path ownership.
- Verify that `origin` identifies `carmanspb/k2-unlocked-platform`. Fetch `origin/develop` before starting new development work. Create standalone development branches from `origin/develop` and target `develop` for their PRs. Use the dependency branch as the base for stacked work.
- For platform behavior changes, run `python3 -m unittest discover -s tests -v` from the repository root. Use the prerequisites in [CONTRIBUTING.md](CONTRIBUTING.md) and the [CI workflow](.github/workflows/verify.yml). For kernel source or configuration changes, run the matching build from the [kernel build guide](docs/development/kernel-build.md).
- Use the [hardware validation procedure](docs/development/kernel-validation.md) for authorized live checks. Preserve the stock boot and recovery paths, printer identity, calibration, and user data. Report host verification separately from printer results.
- Follow the [platform documentation guide](.agents/documentation.md) for where to place architecture, development, and recovery guidance.
- For versioning and release tasks, follow the [Platform release instructions](.agents/releases.md).

## Platform versioning and compatibility

- Compare the pinned Alpine minirootfs and production kernel with the previous
  release. An Alpine patch within one series or a kernel change increments
  the Platform patch once. Keep Alpine pinned for kernel-only work.
- A different Alpine major or minor series proposes the next Platform major.
  Require the owner's explicit major selection before release. Preserve the
  existing APK feed for compatible patches and minor revisions.
- Updater, installer, assembly, CI, documentation, tests and application-only
  changes leave the Platform version unchanged. Count shared code only when it
  affects the production kernel or boot image. Deliver service changes by APK.
- Keep the kernel and Compatibility Check versions independent. A check-only
  change must leave Platform unchanged. Preserve the documented installer
  URL, stable download selection and explicit release tags. Verify the check
  uses the intended kernel before publication.
- When editing version rules, test both version selection and reuse of the
  previous release assets. Cover Alpine patches, series changes, kernel-only
  changes and unchanged inputs. See [Platform versioning](docs/development/platform-versioning.md).
