# Verify repository protection

Maintainers can use this guide to compare the saved rulesets with GitHub's
effective settings. Follow the
[shared setup procedure](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/repository-protection.md)
when authorized to apply a change.

1. Confirm the repository's default branch.
2. Compare the settings for `main` and `develop` with the saved rulesets:
   - [Branch protection](../../.github/rulesets/branch-protection.json).
   - [Owner-only merges](../../.github/rulesets/owner-only-merges.json).
   - [Develop verification](../../.github/rulesets/required-verification.json).
   - [Main promotion checks](../../.github/rulesets/main-promotion-checks.json).
3. Confirm that the required checks run successfully before applying the
   rulesets. For the exact-revision promotion check, follow the
   [rollout procedure](platform-versioning.md#roll-out-the-promotion-check).
4. Check active enforcement, the owner-only pull request bypass, and the
   main-only merge-commit restriction in GitHub after applying a change.

The verification job runs host tests. Hardware validation has a separate
[acceptance procedure](kernel-validation.md).
