# Code quality

1. **Understand the behavior before editing.** Read the relevant entry points, callers, and tests. State the goal, the expected outcome, and what must remain compatible. Understand how the code represents the activity it supports, and surface assumptions that affect the result. Break substantial changes into verifiable steps.

2. **Resolve uncertainty in proportion to its impact.** Use repository evidence to settle routine questions. Ask when an ambiguity would materially alter scope, behavior, or compatibility. When several approaches are viable and the tradeoff matters, explain the options and recommend the simplest one that meets the requirements.

3. **Write for the next maintainer.** Use names that express meaning and effects. Keep the main path easy to follow and related decisions together. Organize code around responsibilities that change together. Treat length and nesting as signals to inspect cohesion. Extract a helper when it clarifies a concept or hides implementation details the caller doesn’t need. Explain non-obvious constraints, invariants, and tradeoffs in comments.

4. **Keep changes focused and reuse what fits.** Match established conventions and preserve behavior outside the request. Look for the existing owner of a rule before adding a new implementation. Introduce abstractions, configuration, or dependencies when they solve a concrete problem. Keep unrelated renaming, formatting, and cleanup out of the diff. When a structural change is needed, make it distinguishable from the behavior change.

5. **Fix the cause and make failures recoverable.** Trace failures to the conditions that caused them and preserve meaningful error signals. For operations that change state, account for partial completion and retry where relevant. Include enough context to diagnose failures while protecting sensitive data.

6. **Verify behavior through the normal interface.** Reproduce a bug before fixing it when practical. Use existing checks and add focused coverage for important behavior they miss. For refactors, verify that observable behavior still holds. Follow the project’s testing guidance and report what passed and what remains unverified.

7. **Review the final diff as a maintainer.** Can a reader follow the main path, find the rule they would change, and tell which check would catch a regression? Simplify the diff wherever it makes those tasks harder. Support claims about behavior with the code that defines it or a check that exercises it.
