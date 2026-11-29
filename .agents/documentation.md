# Platform documentation routing

Read the shared [documentation audience policy](https://github.com/carmanspb/k2-unlocked/blob/main/.agents/documentation.md) and [privacy policy](https://github.com/carmanspb/k2-unlocked/blob/main/docs/development/documentation-privacy.md).

- Keep architecture contracts in `docs/architecture/`, repeatable build/validation procedures in `docs/development/`, and user recovery steps in `docs/recovery/`.
- Keep acceptance criteria and limitations in the guides. Put run outcomes, hardware-result matrices, progress and rollout summaries in the relevant PR or release record; keep raw evidence outside Git. Do not create a reports folder under `docs/` or move research logs to another documentation page.
- Keep agent instructions in `AGENTS.md` or `.agents/`. Link to developer procedures rather than embedding agent workflows in them.
- Use the shared issue policy for routing: all K2 Unlocked bugs and improvements use the main tracker; implement changes in the owning component.
- Check references and headings after moving or replacing a guide. Use humanizer and keep wording concise and specific.
