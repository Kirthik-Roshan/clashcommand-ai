# ClashCommand AI coding rules

- Read this file, `README.md`, and the code you will change. Identify the human
  owner, task, branch, and existing changes before editing.
- Work from current `main` on one short-lived branch. Stay within your assigned
  paths. Leave teammate work intact. Keep changes small and task-specific.
- The Pydantic wire contract and shared examples belong to Developer 1. Agree on
  contract changes with every affected owner, and update consumers and examples
  together. Get human approval before a cross-module architectural change.
- Keep sources with the game facts they support. Label synthetic fixtures and
  mock output. Preserve unknown values. Base claims about behavior, completed
  work, and test or latency results on actual execution.
- Keep keys, tokens, private configuration, and uploaded player data out of Git
  and event payloads. Use environment variables for local secrets.
- Add or update tests for the behavior you change. Run your module's checks and
  the foundation tests when touching integration points. Report changed files,
  assumptions, actual results, limitations, and integration steps.
- Reuse existing functions and dependencies. Discuss any blocker with the
  relevant owner before adding a workaround that changes the agreed interface.
- Leave commits, pushes, merges, and destructive Git commands to the human
  unless explicitly approved. Never force-push or discard teammate work. Merge
  through a pull request after a second developer reviews the actual diff.
- The assigned human reviews and can explain all AI-written code in their PR.
