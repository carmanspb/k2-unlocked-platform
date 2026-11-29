# Repository protection

Follow the [shared protection policy](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/repository-protection.md). The [Main Protection configuration](../../.github/rulesets/main-protection.json) targets the default branch, requires PRs and resolved threads, blocks deletion/force pushes and restricts updates to administrator bypass. Keep the human owner as the sole administrator. Administrator Always bypass permits the owner's emergency direct updates; agents must never use it.

Disable auto-merge and enable deletion of merged task branches. CODEOWNERS records ownership; it does not enforce approval. The `Verification` workflow runs host tests without printer access. The [Required Verification configuration](../../.github/rulesets/required-verification.json) requires that check; apply it after the first successful workflow run.

Apply or update the saved ruleset using the shared procedure. Recheck the effective branch rules after changing visibility, plan, permissions or protection settings. Configured rules are not proof of enforcement. GitHub plan restrictions can prevent private-repository rulesets; see [GitHub ruleset availability](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets).
