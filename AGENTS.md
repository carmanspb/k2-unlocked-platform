# K2 Unlocked Platform agent instructions

Platform is part of K2 Unlocked. Follow the [main AGENTS.md](https://github.com/carmanspb/k2-unlocked/blob/main/AGENTS.md). Prefer `../k2-unlocked/AGENTS.md` after verifying that the sibling's Git remote identifies `carmanspb/k2-unlocked`. Use GitHub if the local file is unavailable. Report when neither source is accessible.

## Platform-specific rules

- Keep the kernel, device trees, root filesystem, OS builds, and boot integration here. Distribution assembly and approved OTA releases belong to K2 Unlocked. Check the [platform layout](docs/architecture/repository-layout.md) for source placement and installed-path ownership.
- Verify that `origin` identifies `carmanspb/k2-unlocked-platform`. Fetch `origin/develop` before starting new development work. Create standalone development branches from `origin/develop` and target `develop` for their PRs. Use the dependency branch as the base for stacked work.
- For platform behavior changes, run `python3 -m unittest discover -s tests -v` from the repository root. Use the prerequisites in [CONTRIBUTING.md](CONTRIBUTING.md) and the [CI workflow](.github/workflows/verify.yml). For kernel source or configuration changes, run the matching build from the [kernel build guide](docs/development/kernel-build.md).
- Use the [hardware validation procedure](docs/development/kernel-validation.md) for authorized live checks. Preserve the stock boot and recovery paths, printer identity, calibration, and user data. Report host verification separately from printer results.
- Follow the [code quality guide](.agents/code-quality.md) when writing, changing, or reviewing code.
- Follow the [platform documentation guide](.agents/documentation.md) for where to place architecture, development, and recovery guidance.
- For versioning and release tasks, follow the [Platform release instructions](.agents/releases.md).
