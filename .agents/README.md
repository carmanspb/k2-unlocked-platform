# Platform agent guidance

Shared PR, issue, privacy and documentation rules are maintained in
[k2-unlocked](https://github.com/carmanspb/k2-unlocked). Do not copy those rules
into this component. Read the applicable shared files before acting.

## Find the shared guidance

1. Check for a sibling checkout at `../k2-unlocked`. If absent, inspect the
   current workspace's immediate project directories for a `k2-unlocked`
   checkout. Do not search unrelated home directories.
2. Verify its Git remote identifies `carmanspb/k2-unlocked`, then read its
   `AGENTS.md` and `.agents/README.md`. Resolve the paths below from that
   checkout's root, not from the platform repository.
3. If no matching checkout is available, read the canonical GitHub files linked
   below through the GitHub connector or authenticated GitHub access. Do not
   assume relative sibling links exist in a standalone platform checkout.
4. If required guidance cannot be read by either route, report the missing
   source before performing the action it governs. Do not invent a local
   replacement policy or silently treat unavailable guidance as permission.

| Topic | Path inside k2-unlocked / canonical fallback |
| --- | --- |
| Shared agent rules | [.agents/README.md](https://github.com/carmanspb/k2-unlocked/blob/main/.agents/README.md) |
| PR follow-up and review handling | [.agents/pull-requests.md](https://github.com/carmanspb/k2-unlocked/blob/main/.agents/pull-requests.md) |
| Issue handling and ownership | [.agents/issues.md](https://github.com/carmanspb/k2-unlocked/blob/main/.agents/issues.md) |
| Documentation audiences | [.agents/documentation.md](https://github.com/carmanspb/k2-unlocked/blob/main/.agents/documentation.md) |
| Human contribution policy | [CONTRIBUTING.md](https://github.com/carmanspb/k2-unlocked/blob/main/CONTRIBUTING.md) |
| Shared PR format | [docs/development/pull-requests.md](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/pull-requests.md) |
| PR template | [.github/pull_request_template.md](https://github.com/carmanspb/k2-unlocked/blob/main/.github/pull_request_template.md) |
| Privacy and portability | [docs/development/documentation-privacy.md](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/documentation-privacy.md) |
| Repository boundaries | [docs/development/repository-layout.md](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/repository-layout.md) |
| Bug reporting | [docs/development/bug-reports.md](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/bug-reports.md) |

## Platform routes

- Source placement and installed-path ownership: [repository layout](../docs/architecture/repository-layout.md).
- Contribution and validation: [CONTRIBUTING.md](../CONTRIBUTING.md).
- PR checks and hardware boundaries: [pull-requests.md](pull-requests.md).
- Documentation placement: [documentation.md](documentation.md).
- Versioning and release tasks: [releases.md](releases.md).
- Build, diagnostics and recovery: [documentation index](../docs/README.md).

Kernel, device trees, OS foundation and boot integration belong here. Distribution assembly and approved OTA releases belong to K2 Unlocked. Keep identity, calibration and recovery protected. Live printer operations require task-specific authorization.
