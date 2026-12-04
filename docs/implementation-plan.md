# ClashCommand AI implementation plan

ClashCommand AI is a decision-support dashboard for Clash of Clans. The 24-hour demo should show two complete workflows. In the War Room, the Critic rejects an over-capacity army, the Tactician corrects it, and the approved plan appears as a blueprint. In the Village Command Center, the reviewer catches a hero upgrade that overlaps a war and approves a schedule that preserves the hero's availability. Both workflows must run offline from labelled fixtures.

## 1. Scope and current state

| Priority | Deliverable | Done when |
| --- | --- | --- |
| P0 | Offline War Room | A labelled base fixture shows its Scout observations, one real rejection, the corrected plan, and an aligned overlay. |
| P0 | Offline Village Command Center | The schedule shows builders, lab, resources, and a deferred hero upgrade with its war conflict. |
| P0 | Agent activity and handoffs | The browser displays actual run status, checks, revisions, and ordered events through the shared API. |
| P1 | Gemini Scout | Given credentials and quota, a screenshot upload yields validated visual observations or an explicit uncertainty or provider error. |
| P1 | Simulation Lab | A seeded, local scenario applies a permitted action, advances state, and logs the outcome. Start only after both P0 workflows pass in the browser. |
| P1 | Recorded replay | A bundled gameplay clip produces timestamped advisory observations. Prerecorded markers are labelled as such. |

Out of scope for the hackathon are game-client control, automated taps, private traffic access, competitive live guidance, hidden-trap inference, a faithful combat engine, and exhaustive game data. Treat official player or village integrations and read-only screen mirroring as future work.

**Repository baseline.** GitHub `main` at `6346c59` contains the foundation, including the Pydantic contracts, seeded SQLite storage, frontend mock payloads, and `AGENTS.md`. D1 has a local implementation of both offline runners and Gemini screenshot intake. Its last local verification passed 23 tests and both offline HTTP smoke runs. That implementation has its own review and integration path. Live Gemini access has yet to be exercised with the team's credentials. D2's game tools and D3's frontend are separate workstreams.

## 2. Architecture

- **Frontend.** React, TypeScript, and Vite. Use a shared client for run submission and polling. Use SVG for buildable map overlays and plain CSS or Tailwind for the command center theme.
- **Backend.** One FastAPI process with typed Pydantic models, explicit Python workflows, background execution, and a small SQLite store. Use one API process per SQLite file. Catalogs and fixtures are versioned JSON.
- **Agent runner.** Each agent receives typed inputs and hands off structured outputs. These roles share a process and can share a model. The runner invokes deterministic tools, records decisions, and alone publishes an approved result.
- **Vision provider.** The optional Gemini Scout accepts a screenshot and returns structured observations. One model call handles the image. Keep credentials server-side, bound time and upload size, and make provider errors visible. The offline routes work without credentials.
- **Tactical loop.** P1 simulation events and actions stay local. The strategic runner can supply a validated policy. Applying a policy during a tick requires a fresh event and valid current state, without an LLM call in the timing path.

```mermaid
flowchart LR
    UI[React command center] --> API[FastAPI submit and polling]
    API --> RUN[Background workflow]
    RUN --> SC[Scout]
    SC --> TX[Battle Tactician]
    TX --> CR[Critic and attack validation]
    CR -->|Revise within limit| TX
    CR -->|Pass| REV[Chief Reviewer]
    RUN --> ECO[Economy and scheduling tool]
    ECO --> REV
    REV -->|Revise village within limit| ECO
    REV --> GATE[Publish approved result or terminal error]
    RUN --> DB[(SQLite snapshots, runs, events)]
    GATE --> DB
    DB --> API
```

### Battle workflow

1. Submit `battle-01` with the versioned `profile-01` fixture, or submit an opted-in Gemini screenshot with profile metadata. Pin the snapshot and catalog version when creating the run.
2. Scout publishes observations with IDs, source, timestamps, and estimated confidence. Preserve unknown buildings and approximate positions. Keep observed structures distinct from suggested deployment points.
3. Tactician consumes the observations and player capabilities and proposes a typed army, entry, and callouts. The offline fixture starts with an 11-slot army against a 10-slot capacity.
4. Critic calls the deterministic attack validator. Check slot totals, unlocks, hero availability, and evidence IDs. On a hard error, pass the actual issue back to the Tactician. Allow one initial proposal and at most two revisions.
5. Chief Reviewer checks that the passing validation belongs to the proposal and pinned input version. Publish the verified blueprint after that gate. Exhausted or unrepairable proposals produce `rejected`, and insufficient evidence produces `needs_input`.

### Village workflow

1. Load the pinned `VillageState`, including resource balances, slot availability, target levels, candidates, and war status. Use the snapshot's `as_of` time as the offline clock.
2. Economy provides an ordering. The scheduling tool uses catalog costs and durations, reserves compatible slots, and debits resources when an upgrade starts. Use a fixed planning horizon and zero assumed future income for the demo.
3. Chief Reviewer uses independent schedule validation to check slots, cost, prerequisites, and war constraints against the original snapshot. Use half-open intervals `[start, end)` so an upgrade ending at war start is allowed.
4. The demo's initial hero upgrade overlaps the declared war. Defer it with `WAR_HERO_UNAVAILABLE`, recompute the schedule, and validate again. The final plan includes a building upgrade and a lab upgrade. An unknown war window that affects a required hero produces `needs_input`.

### Environment boundaries

| Environment | Input | Effect |
| --- | --- | --- |
| Offline fixture | Synthetic observations and versioned snapshots | Advisory plan and real validation events. |
| Screenshot | PNG or JPEG and declared player capabilities | Advisory observations and blueprint. Unknown data remains unknown. |
| Local simulation | A seeded state, per-tick events, and an approved policy | Only the simulator changes state. Check `expected_version`, allowed actions, and idempotency before applying. |
| Replay | Timestamped frames or clearly labelled recorded markers | Advisory display. Preserve the recording. |

For simulation, start with low hero health and one ability action. Consume each action key once. Reject stale state, unavailable abilities, and uncertain events. Measure event-to-decision time with a monotonic clock and label simulated events explicitly.

## 3. Shared contracts and data

The source of truth is [`backend/app/contracts/`](../backend/app/contracts/) with validated examples in [`contracts/examples/`](../contracts/examples/). Developer 1 owns contract changes and coordinates them with each affected developer.

| Contract | Owner at the boundary | Use |
| --- | --- | --- |
| `PlayerProfile`, `VillageState` | D1 wire format, D2 fixture and catalog facts | Versioned capabilities, resources, slot availability, prerequisites, and war context. |
| `BuildingObservation` | D1 wire format, Scout or D2 fixture | Image coordinates, identification, confidence, provenance, and timestamp. |
| `BattleProposal`, `VillageProposal` | D1 runner | Run ID, input version, proposal ID, attempt, and typed plan. `AgentProposal` is their tagged union. |
| `AttackPlan`, `UpgradePlan` | D1 wire format, D2 validation | Army and blueprint callouts, or scheduled and deferred upgrades. |
| `ValidationResult`, `AgentEvent` | D1 event format, D2 tool outputs | Proposal and version binding, issue codes, ordered event sequence, and measured durations. |
| `BattleState`, `BattleEvent`, `AgentAction` | D1 contracts, D2 simulation | P1 state versions, event provenance, and typed commands. |

Coordinates are normalized to `[0,1]` from the uploaded image's upper-left origin. Use UTC timestamps, integer counts, stable IDs, and explicit units. Store source documents under `data/raw/` as they arrive. D2 normalizes a narrow catalog of known records with source references and a catalog version. Keep synthetic fixtures separate from sourced values. An unknown cost or capacity cannot satisfy a hard check.

### API for the frontend

| Endpoint | Expected behavior |
| --- | --- |
| `GET /api/v1/health` | Backend liveness for the local dev proxy. |
| `GET /api/v1/profiles/{id}` and `GET /api/v1/villages/{id}` | Read snapshots. Optional `version` selects a pinned snapshot. |
| `POST /api/v1/runs` | JSON for offline battle or village. Multipart for Gemini, with JSON text in `request` and the screenshot file in `image`. Returns `202` with `run_id` and `status`. |
| `GET /api/v1/runs/{id}` | Read status, pinned input, and terminal result or structured error. |
| `GET /api/v1/runs/{id}/events?after=0&limit=100` | Read ordered log events. Advance the cursor using `next_after` and drain remaining pages after termination. |

```json
{
  "schema_version": 1,
  "kind": "battle",
  "mode": "fixture",
  "fixture_id": "battle-01",
  "profile": {"id": "profile-01", "version": 1}
}
```

Run states are `queued`, `running`, `approved`, `rejected`, `needs_input`, and `failed`. Only `approved` has an approved plan. Show issue codes and messages in the log. Handle `409` by refetching the current snapshot and letting the player resubmit. Invalid input returns `422`. If Gemini configuration is missing, show the offline option. Provider failures such as quota, timeout, and invalid structured output are terminal and stay visible on the run. Interrupted jobs become `RUN_INTERRUPTED` on restart of the single-process API. Preserve completed runs and events.

## 4. Three independent workstreams

| Owner | Branch | Owned paths | Independent development and tests |
| --- | --- | --- | --- |
| **D1 · Backend and integration** | `feat/d1-agent-runner` | `backend/app/main.py`, `backend/app/db.py`, `backend/app/submission.py`, `backend/app/agents/`, `backend/app/contracts/`, D1 tests, dependencies, and shared docs/examples | Use in-repo fixture adapters. Verify both POST → poll → terminal flows with a temporary SQLite database. Exercise Gemini with a mocked provider. |
| **D2 · Game tools and data** | `feat/d2-game-tools` | `backend/app/game/`, `backend/tests/game/`, `data/` | Import the shared Pydantic models and call pure validators and scheduler directly from tests. Use synthetic and sourced values with explicit provenance. |
| **D3 · Frontend and UX** | `feat/d3-frontend` | `frontend/` | Render shared JSON payloads through a mock API client. Keep the same client interface when adding the Vite proxy and HTTP polling. Test the UI without starting the backend. |

### D1 checklist

- [ ] Publish the offline battle and village runners for review. Keep the API schemas and fixture behavior available while other modules are developed.
- [ ] Keep Gemini credentials in local environment configuration. Confirm an available image model and project quota before a live smoke test. Verify image upload, structured output, and plain failures with mocks even when credentials are unavailable.
- [ ] Connect D2's validators and scheduler at the runner's existing fixture adapter call sites. Map any catalog differences in the adapter. Keep the HTTP envelopes stable.
- [ ] Review D2 and D3 handoffs and coordinate the clean-checkout demo.

### D2 checklist

- [ ] Create a source-aware catalog and a reproducible capacity fixture. Implement `validate_attack(proposal, profile, observations, catalog) -> ValidationResult`.
- [ ] Implement `schedule_upgrades(village, ranked_ids, catalog) -> UpgradePlan` and `validate_schedule(proposal, village, catalog) -> ValidationResult`. Replay the schedule independently of the ranking and scheduling logic.
- [ ] Supply fixture data for the exact-balance build, available lab, and hero war conflict. Test unavailable troops and heroes, unknown costs, overlapping slots, and the war boundary.
- [ ] Attempt Simulation Lab only if both browser flows pass. Keep the test scenario seeded and label simulated outputs.

### D3 checklist

- [ ] Build a dark command center with War Room, Village Command Center, and Agent Logs. Keep the battlefield image central, use restrained gold highlights, and label uncertainty and failures.
- [ ] Match the SVG coordinate space to the rendered image bounds, including resize. Add selection so a callout highlights its marker.
- [ ] Display builder and lab slots, resource costs, the war window, and reasons for deferred upgrades. Show queued, running, terminal, and recoverable error states.
- [ ] Implement incremental event polling and switch the client from mocks to the local `/api` proxy. Display fixture and model provenance clearly. Test the rejection-to-approval sequence in the browser.

## 5. Git and AI workflow

Start each task from clean, updated `main`. Keep one owner per directory and open small PRs early. Each PR gets a review from another developer. Feature code reaches `main` through PRs. Coordinate shared-contract changes before editing them and update the examples and consumers together.

```bash
git switch main
git pull --ff-only origin main
git switch -c feat/d2-game-tools
```

From the feature branch, sync without rewriting teammate history:

```bash
git fetch origin
git merge --no-edit origin/main
```

If there is a conflict, read both changes, involve the relevant owner, stage the resolved files, run affected checks, and complete the merge with `git merge --continue`. Push the feature branch, then open a PR targeting `main`. Include the actual checks, linked dependencies, and any contract impact. D1 coordinates merge order.

Each AI session reads [`AGENTS.md`](../AGENTS.md), names the human owner and branch, and edits only its task paths. Preserve teammate work and source data. Report actual test outcomes and blockers. Keep secrets and player uploads out of Git and logs. Human approval is required for AI-assisted commits, pushes, merges, and cross-module architecture changes.

### Merge order and time checkpoints

| Hours | Integration checkpoint |
| --- | --- |
| 0–2 | Confirm the three owners, shared payloads, and the first fixture. Branch from the foundation. |
| 2–6 | D1 exercises the runners. D2 opens the pure battle tool PR. D3 opens the mock-backed War Room PR. Merge tool and UI work independently when green. |
| 6–12 | Connect D2's battle tools and wire D3's client to the API. Demonstrate rejection, revision, and the approved blueprint from the browser. Follow with the village flow. |
| 12–18 | Rehearse both offline flows. Use remaining time for Gemini or the local simulation only after the offline demo passes. |
| 18–24 | Freeze scope, rerun checks from clean `main`, verify the recorded demo path and credits, and rehearse the final walkthrough. |

## 6. Verification and demo acceptance

| Check | Expected result |
| --- | --- |
| Backend suite | Run `python -m unittest discover -s backend/tests -v` from the repository root. Verify API, SQLite lifecycle, fixtures, tool behavior, and provider failure paths. |
| Offline battle API and browser | `202` returns a run ID. Events show `ARMY_CAPACITY_EXCEEDED`, one revision, passing validation, and approval. The overlay uses the corrected plan. |
| Offline village API and browser | `202` returns a run ID. Events show `WAR_HERO_UNAVAILABLE`, a revised schedule, and approval. The UI explains the deferred hero and shows builder and lab assignments. |
| Failure paths | Stale snapshots return `409`, unknown facts stay unknown, failed validation settles without approval, and polling can resume using the last sequence number. |
| Frontend checks | Run the branch's typecheck and production build. Confirm overlay alignment after resize and verify the UI with fixture mode over the actual API. |
| Gemini, if available | Run a screenshot with the team's configured model. Record actual observations, uncertainty, and measured latency. Keep the offline rehearsal independent of provider access. |
| Simulation, if shipped | Trigger low hero health, apply one eligible action, and show the state version increase. Retry the event and verify the ability is consumed once. |

Demo the War Room first. Show the Critic's rejection and point to the approved deployment overlay after revision. Then switch to Village and show how the independent review protects the required hero during war. Keep the event feed visible and show the checks that actually ran. Use the startup commands in [`README.md`](../README.md) for the final clean-checkout rehearsal.
