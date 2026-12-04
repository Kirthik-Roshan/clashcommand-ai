# ClashCommand AI

ClashCommand AI is a decision-support workspace for scouting enemy bases, checking attack plans, scheduling upgrades, and rehearsing tactical reactions. The offline Ember Pass scenario uses synthetic game data and runs the same validators, scheduling tools, and event logging used by the app.

[Editable Figma design](https://www.figma.com/design/YvOYkK6C6K814H8UkeDx3D)

## Start on Windows

Install Python 3.12 and Node.js 22.12 or newer. From a PowerShell terminal at the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

Open [ClashCommand AI](http://127.0.0.1:8000/). [OpenAPI](http://127.0.0.1:8000/docs) exposes the backend routes. The single FastAPI process serves the production frontend and local API on the same origin.

For frontend development, start Uvicorn with `--reload` and run `npm.cmd --prefix frontend run dev` from a second terminal. Open [the Vite server](http://127.0.0.1:5173/). It proxies `/api` to port 8000. Set `$env:CLASH_DEV_API` before starting Vite if the API uses a different local port. On macOS or Linux, use `.venv/bin/python` and `npm`.

| Setting | Default or behavior |
| --- | --- |
| `GEMINI_API_KEY` | Optional. Use the canonical server-side credential. `GOOGLE_API_KEY` remains a compatibility fallback. |
| `GEMINI_MODEL` | Optional. Required together with a key for screenshot mode. Check the model and quota in your project. [Gemini 3.1 Flash-Lite model documentation](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite) |
| `CLASH_DB_PATH` | Optional. Defaults to `.local/clash.sqlite3`. Use one API process per database. |

The backend reads a root `.env` at startup. Environment variables take precedence. To opt in to Gemini, run `Copy-Item .env.example .env` if you have yet to create one. Fill in the key and model, restart the API, and open **War Room → Screenshot**. Analyze a PNG or JPEG up to 5 MiB and 16 megapixels. Scout sends the image to Gemini. The original stays in the browser for the overlay. SQLite stores structured observations and workflow results. To request Gemini’s strategy proposal as well, select **Ask Gemini to draft the training strategy**. The strategy still uses the synthetic training catalog and must pass deterministic validation.

## Guided demonstration

1. Open **Command Center → Start guided demo**. The War Room renders the synthetic battlefield and Scout’s recorded observation. Select the numbered marker to inspect its confidence and provenance.
2. Read the first Critic validation. It rejects an 11-slot army against the 10-slot profile. The Tactician corrects the loadout, the Critic validates it, and the Chief publishes the approved blueprint.
3. Open **Simulation Lab** and select **Advance 5s**. The simulated hero drops to 60%, the local policy checks the current observation and ability, and the hero recovers to 80%. Advance again to confirm that the spent ability stays unavailable.
4. Open **Village Planner**. The reviewer flags a hero upgrade during the scheduled war. The revised plan defers the hero and schedules the building and research upgrades. Enable **Edit training inputs** to change resources, builders, lab availability, candidates, or the war window and regenerate.
5. Open **Agent Command**. Select a persisted battle or village run and filter its chronological events by agent. Durations displayed per event come from the corresponding timed execution.
6. Open **Battle Monitor → Load training clip** and press play. The synthetic clip passes through the same sampled frame comparison as an MP4 or WebM selected with **Open recording**. On the bundled clip, the transition around four seconds triggers a visual-change advisory.

In Simulation Lab, select a scenario, start or reset it, then play or advance in 5-second ticks. The speed control changes how quickly ticks are submitted. Disable automatic ability decisions for manual stepping and select **Run agent tick** to evaluate an action on the next simulated tick. If an approved screenshot plan includes the demo hero, select **Use approved hero contingency** to run its typed policy in the simulator. **Inject trap damage** and **Cast demo spell** each advance a tick. The cast consumes one simulated spell and a repeated cast is rejected.

For optional Android mirroring, install [scrcpy](https://github.com/Genymobile/scrcpy), connect your device, and run `scrcpy --no-control`. Select **Share capture window** in Battle Monitor and choose scrcpy. The browser requests window video only. Alternatively, run `scrcpy --no-control --no-audio --record=replay.mp4` and open the completed file in Battle Monitor. [scrcpy controls](https://github.com/Genymobile/scrcpy/blob/master/doc/control.md) · [scrcpy recording](https://github.com/Genymobile/scrcpy/blob/master/doc/recording.md)

## Architecture

- **React, TypeScript, Vite and Tailwind CSS** render the six workspaces and shared panels. The battlefield markers use coordinates normalized against the full image. Browser video playback and frame sampling share one local pipeline for recordings and window capture.
- **FastAPI, Pydantic and SQLite** handle versioned inputs, asynchronous run submission, dashboard polling, and ordered, durable events. A restart marks interrupted analysis runs as failed so users can submit them again. The simulator keeps bounded sessions in memory and checks the expected state version before applying a tick.
- **Scout** records structured fixture or Gemini observations. **Battle Tactician** creates a local or Gemini proposal and accepts structured validation feedback. **Critic** checks army and spell capacity, unlocks, heroes, and evidence. **Chief Reviewer** gates battle publication and independently validates village schedules. **Economy Agent** uses the catalog-driven scheduler and regenerates around rejected war conflicts. Battle and village workflows stop after at most three proposals.
- The **tactical loop** evaluates a local, typed ability policy against a fresh simulated event. It checks source, confidence, actor, available action, and state version. Its decision duration is measured with a monotonic timer. Video sampling reports measured frame-change analysis and never calls the strategic loop per frame.

Wire models live in [backend/app/contracts](backend/app/contracts), contract examples in [contracts/examples](contracts/examples), and sourced synthetic fixtures in [data/fixtures](data/fixtures). The [implementation plan](docs/implementation-plan.md) documents the original workstreams and design rationale. The Ember Pass banner was carried over from the workspace’s existing frontend. The training battlefield and replay are synthetic artwork and footage prepared for this demo.

## Verify

Build before Playwright so it can exercise the same-origin production frontend. The browser tests start their own API process with an isolated SQLite database and Gemini disabled. Screenshots are written to `.local/screenshots`.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
npm.cmd --prefix frontend run build
Push-Location frontend
npx.cmd playwright install chromium
npm.cmd test
Pop-Location
```

To use installed Microsoft Edge, set `$env:CLASH_E2E_CHANNEL = 'msedge'` before testing. Set `CLASH_E2E_PYTHON` when your interpreter is outside the repository’s `.venv`.

## Known limits

- Training profiles, costs, rates, and simulation mechanics are synthetic. Real account imports and a verified real-game catalog require independent data and access. Alternate entries reuse a validated loadout. Their in-game safety and odds are unknown.
- Replay alerts identify significant pixel changes. Game timer, hero health, spell availability, and trap recognition from real footage remain unknown. The simulation demonstrates an ability decision using typed synthetic state.
- Gemini end-to-end verification requires a working project key and model. Live Android capture should be verified with a physical device. This is a local, single-user demo and its replay and capture features are read-only.
