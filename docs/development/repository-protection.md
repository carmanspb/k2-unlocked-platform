# Configuring repository protection

This guide is for maintainers applying the versioned GitHub rulesets. Start with the
shared [protection setup
procedure](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/repository-protection.md).

## Saved configurations

| Configuration | Purpose |
| --- | --- |
| [Main Protection](../../.github/rulesets/main-protection.json) | Protects the default branch with pull requests, resolved review threads, deletion/force-push restrictions and administrator bypass. |
| [Required Verification](../../.github/rulesets/required-verification.json) | Requires the `Verification` check after the workflow has run successfully. |

`CODEOWNERS` records review ownership; it does not independently prevent a push or
enforce approval. The administrator Always bypass supports the owner's emergency direct
changes. Normal changes follow the contribution/PR process.

## Applying and checking settings

Keep auto-merge disabled and deletion of merged task branches enabled. Apply the saved
rulesets using the shared setup procedure, then inspect the effective rules for the
actual default branch and confirm the required check name.

Recheck effective rules after changes to the plan, visibility, permissions or protection
settings. A saved JSON file or a configured Active state is not proof that GitHub
enforces it. Some private-repository plans do not support rulesets; see [GitHub ruleset
availability](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets).

The Verification workflow runs host tests without accessing a printer. Its result checks
repository software, not installation or physical compatibility.
