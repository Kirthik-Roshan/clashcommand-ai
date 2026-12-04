# clash-of-commits
Building an Agentic AI system to play Clash of Clans efficiently

ClashCommand AI is a decision-support demo for planning attacks and village upgrades. The backend serves offline workflows through FastAPI, with shared Pydantic contracts, SQLite persistence, and mock payloads for parallel frontend development.

## Run the foundation

From the repository root with Python 3.12 and PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload
```

On macOS or Linux, use `.venv/bin/python` in place of `.\.venv\Scripts\python.exe`.
Open `http://127.0.0.1:8000/docs` for OpenAPI. Try these URLs with the server running:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
Invoke-RestMethod http://127.0.0.1:8000/api/v1/profiles/profile-01
Invoke-RestMethod http://127.0.0.1:8000/api/v1/villages/village-01
```

Startup creates `.local/clash.sqlite3`. Set `CLASH_DB_PATH` to use a different file. Snapshots are seeded from `contracts/examples/snapshots.json` by ID and version. Runs and events persist in that database across restarts. The fixtures use synthetic numbers and IDs. Keep real source material, when available, under `data/` with provenance.

### Run the offline demos

With the server running, submit both examples. Use each returned ID to poll the result and event log:

```powershell
$api = 'http://127.0.0.1:8000/api/v1'
foreach ($scenario in 'battle', 'village') {
    $fixture = Get-Content "contracts/examples/$scenario.json" -Raw | ConvertFrom-Json
    $run = Invoke-RestMethod "$api/runs" -Method Post -ContentType 'application/json' -Body ($fixture.request | ConvertTo-Json -Depth 8)
    do {
        $result = Invoke-RestMethod "$api/runs/$($run.run_id)"
        if ($result.status -in 'queued', 'running') { Start-Sleep -Milliseconds 250 }
    } while ($result.status -in 'queued', 'running')
    $result | ConvertTo-Json -Depth 12
    Invoke-RestMethod "$api/runs/$($run.run_id)/events?after=0&limit=100" | ConvertTo-Json -Depth 12
}
```

The battle Critic rejects an 11-slot proposal and the Chief Reviewer approves its 10-slot revision. The village reviewer detects a hero upgrade overlapping the war window. The revised schedule defers that hero and schedules building and research upgrades within the gold, elixir, builder, and lab limits. Both demos use synthetic fixtures and execute the checks at runtime.

Use one API process per SQLite file. On restart, a run interrupted while queued or running gets a `RUN_INTERRUPTED` failure and can be submitted again.

### Try Gemini Scout

Set `GEMINI_API_KEY` locally. Set `GEMINI_MODEL` to an image-capable model available to your project and restart the server. For example, check `gemini-3.1-flash-lite` and its quota in AI Studio before selecting it. With PowerShell 7:

```powershell
$metadata = '{"kind":"battle","mode":"gemini","profile":{"id":"profile-01","version":1}}'
$run = Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/runs' -Method Post -Form @{
    request = $metadata
    image = Get-Item -LiteralPath './screenshot.png'
}
```

The `request` part is a JSON string and `image` is a PNG or JPEG file up to 5 MiB and 16 megapixels. The server sends the screenshot to Gemini in this mode and persists structured observations. Keep the uploaded image in the frontend for the overlay. Poll the same run and events endpoints as in fixture mode. Model observations carry `source: "model"` and low-confidence classifications become unknown. With `profile-01`, the resulting army still uses demo units. A manual profile receives `CATALOG_REQUIRED` until verified game data is available.

## Three-person split

| Owner | Paths | First PR and demo responsibility |
| --- | --- | --- |
| Developer 1 · Backend and integration | `backend/app/main.py`, `backend/app/submission.py`, `backend/app/db.py`, `backend/app/contracts/`, `backend/app/agents/`, `backend/tests/test_foundation.py`, `backend/tests/agents/`, backend dependency files, `contracts/`, `.github/`, root files | Own offline workflows, Gemini screenshot intake, PR coordination, and integrated demo tests. |
| Developer 2 · Game data and tools | `backend/app/game/`, `backend/tests/game/`, `data/` | Implement `validate_attack`, `schedule_upgrades`, and `validate_schedule` as pure functions. Supply one screenshot observation fixture, one army-capacity rejection, and one village war conflict. Own simulation if core integration finishes early. |
| Developer 3 · Frontend | `frontend/` | Build the War Room overlay, village schedule, and shared activity feed with `contracts/examples/`. Wire to the poll API using the Vite `/api` proxy. Rehearse the browser demo. |

Each developer owns their API-facing adapter and tests. Developer 2's functions take typed proposals or states and plain catalog data. Developer 1 calls the functions from the runner. Game modules import the contracts and remain usable without the API or database.

### Handoffs

1. **Foundation handoff.** Assign the three roles, pull `main`, and review the contract and mock payloads together. Coordinate any follow-up contract changes through a PR.
2. **Parallel work.** Developer 1 runs workflows using the fixture adapters under `backend/app/agents/`. Developer 2 implements validators and fixtures. Developer 3 builds against the shared JSON examples. Open each PR early.
3. **First integration.** Merge Developer 2's pure tools and Developer 3's mock-backed UI independently. Developer 1 wires the battle flow, followed by village. Switch the UI to the live local API once both flows use the agreed wire format.
4. **Demo freeze.** Run the offline battle and village flows from clean `main`. Show the real capacity rejection and revision with an overlay, then the war conflict alongside the validated schedule. If provider access is available, rehearse a Gemini screenshot run. Add simulation only after the offline demo works.

## Contract and storage handoff

`GET /api/v1/runs/{run_id}/dashboard?after=0&limit=25` returns one consistent snapshot for a dashboard poll. `run` contains status and the approved battle or village plan. `panel_events` contains the latest event of each kind per agent stage, even when the activity cursor has caught up. `activity` contains the incremental log page. Poll this endpoint for the current battle and for the village run when that card is active.

| Dashboard panel | Data binding |
| --- | --- |
| Enemy Base Analysis and Scout | Display the selected image or labelled fixture in the browser. Draw normalized observation positions from the Scout event. Group visible building IDs by count and preserve unknowns. |
| Attack Strategy and Blueprint | Use the approved battle plan's army, spells, entry point, and callouts. Resolve `evidence_ids` against Scout observations. |
| Agent statuses, Critic, and Chief Reviewer | Use `panel_events` for stage and validation summaries, `run.status` for the final decision, and `activity` for the complete rejection and revision history. |
| Village Planner | Use the approved village plan's scheduled and deferred entries. Group costs by resource and calculate elapsed time from schedule dates. |
| Live Battle Monitor, Tactical Alerts, and Simulator | In Simulation Lab, use the seeded state, `hero_hp_low` and `timer_changed` events, and applied actions. Label the monitor as simulated. The screenshot workflow has no live battle data, hidden-trap locations, hero health, success odds, or predicted stars. |

- `backend/app/contracts/game.py` defines player and village snapshots, observations, and the optional simulator types. `AgentAction` is a discriminated union. Coordinates use the original image's top-left origin with `x` and `y` in `[0,1]`. Time fields are timezone aware and serialize in UTC.
- `backend/app/contracts/runs.py` defines run requests and responses, plans, proposals, validation, and event pages. Every request has a battle or village `kind`, an explicit `fixture` or `gemini` mode, and an input ID/version. Result `kind` matches the run. An approved run has a result and an unsuccessful terminal run has a structured error.
- `contracts/examples/battle.json` and `village.json` contain `request`, `accepted`, `run`, and `events` from representative mock flows. The canned events are UI examples. A real runner writes its own events and timings.
- `SqliteStore` owns three tables for versioned snapshots, runs, and ordered log events. Use `create_run(request, catalog_version)`, `start_run(run_id)`, `append_event(run_id, details)`, and `finish_run(...)`. Creating a run pins its snapshot version. Submitting a stale version returns HTTP `409` with `current_version`.
- For an approved finish, pass the result and a passing `ValidationResult` for its proposal ID and pinned input version. The workflow is responsible for obtaining that result from a deterministic validator and approving the candidate after review. Limit each workflow to one initial proposal and two revisions.
- Read event pages using `GET /api/v1/runs/{run_id}/events?after=0&limit=100`. Set `after` to each response's `next_after` and drain the remaining pages after terminal status. Each event is keyed by `(run_id, seq)`. `validation_completed.data` follows `ValidationResult`. Put plain summaries in `data` and `duration_ms` only where measured.
- `POST /api/v1/runs` accepts JSON for offline battle and village runs and multipart form data for Gemini battles. Accepted submissions return `202` and a run ID. Missing Gemini configuration returns `503 GEMINI_NOT_CONFIGURED`.
- The runners call `validate_attack`, `schedule_upgrades`, and `validate_schedule` from `backend/app/game/`. Offline runs use the source-labelled catalogs under `data/fixtures/` and retain the same API envelopes.

The tool interface for the first handoff is `validate_attack(proposal, profile, observations, catalog) -> ValidationResult`, `schedule_upgrades(village, ranked_ids, catalog) -> UpgradePlan`, and `validate_schedule(proposal, village, catalog) -> ValidationResult`. Declare the catalog type in `backend/app/game/`. For the synthetic scenarios, `demo-troop` costs one army slot, `demo-building-02` uses 100 gold and two builder hours, and `demo-troop-02` uses 150 elixir and one lab hour. Choose a fixture hero-upgrade duration and priority that produce a war-window overlap. Keep war windows half-open and use the fixture's `as_of` time as the planning clock.

### Run the seeded Simulation Lab

`POST /api/v1/simulations` starts the synthetic `low-hero-health` scenario. Read or refresh a session with `GET /api/v1/simulations/{id}` and advance a tick with `POST /api/v1/simulations/{id}/step`, sending `{"expected_version": 1}` for the first step. The response includes the resulting state, events from the tick, any applied ability, and measured decision duration. Use the returned `state.version` for the next step. Stale retries return `409` with the current version. Simulation sessions are in memory and reset with the API process.

## Git workflow

The initial foundation is the starting point on `main`. All subsequent work goes through task branches and PRs. Begin each task in a clean checkout, and use a descriptive branch name that records the owner and task.

```powershell
git status --short
git switch main
git pull --ff-only origin main
git switch -c feat/d2-game-tools
```

To sync a task in progress, first commit task changes or set them aside. Resolve conflicts with the other owner, stage the resolutions, test, and use `git merge --continue` if Git stopped for conflicts.

```powershell
git fetch origin
git merge --no-edit origin/main
```

Stage only task files, inspect the diff, and commit locally. Then push the task branch and open a PR targeting `main`.

```powershell
git diff --cached --check
git commit -m "Implement game tools"
git push -u origin HEAD
gh pr create --base main --fill
```

Include the checks you ran, their results, and any dependency on another PR. One other developer reviews each PR. Developer 1 merges after the review and checks, using squash merges for task PRs. Keep `main` runnable, avoid direct pushes and force pushes, and sync `main` again before the next task.
