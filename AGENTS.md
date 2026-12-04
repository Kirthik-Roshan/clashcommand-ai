# ClashCommand AI coding rules

- Read this file, `README.md`, and the code you will change. Identify the human owner, task, branch, and existing changes before editing.
- During the owner-authorized full-stack integration, work from current `main`. The integration owner may edit across modules and commit and push verified milestones directly to `main`. For later collaboration, follow the workflow the human owner specifies.
- Reuse the existing API and game tools. Keep Pydantic contracts, examples, event consumers, and browser screens compatible. Update affected consumers and examples together for contract changes.
- Preserve the purpose of teammate work. Never force-push, rewrite history, discard local changes, overwrite remote commits, or bypass branch protection. Fetch before pushing and reconcile new work safely.
- Keep sources with the game facts they support. Label synthetic data and mock output. Preserve unknown values. Base completion, verification, and latency claims on actual execution.
- Keep credentials, private configuration, and uploaded player data out of Git and event payloads. Use environment variables or the untracked root `.env` for local secrets.
- Add or update tests for changed behavior. Run backend checks, the frontend build, and integration tests when touching their respective paths. Report changed files, assumptions, verified results, limitations, and startup steps.
