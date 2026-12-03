# Verify repository protection

Maintainers can use this guide to compare the saved rulesets with GitHub's
effective settings. Follow the
[shared setup procedure](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/repository-protection.md)
when authorized to apply a change.

1. Confirm the repository's default branch.
2. Compare its rules with the [default branch protection](../../.github/rulesets/main-protection.json)
   and [required checks](../../.github/rulesets/required-verification.json).
3. Confirm that the check called `Verification` runs successfully before
   requiring it. Check active enforcement and the maintainer bypass in
   GitHub after a change.

The verification job runs host tests. Hardware validation has a separate
[acceptance procedure](kernel-validation.md).
