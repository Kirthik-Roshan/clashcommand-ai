# ClashCommand AI

**Scout the base, review an attack plan, and get spoken guidance while you play.**

ClashCommand is a local desktop companion for Clash of Clans. Upload an enemy-base screenshot or capture one from your Android phone, then review entry points, deployment markers, and spell cues in a single War Room. During a battle, Gemini Live can speak short callouts while you keep playing on the phone.

[Explore the features](#feature-tour) · [See how it works](#how-it-works) · [Set up on Windows](#set-up-on-windows)

![ClashCommand War Room showing the Scout Board, Android preview, recovery monitor, and AI resource monitor](docs/images/war-room.png)

*The War Room before a phone or screenshot is connected.*

## Feature tour

| Workspace | What you can do |
| --- | --- |
| **Scout Board** | Upload a PNG or JPEG up to 5 MiB, capture the Android preview manually, or let the app grab a stable screenshot when it recognizes the in-game Scout screen. Confirm the entire enemy base is visible before starting analysis. |
| **Attack Orders** | Compare the primary and alternate strategies on the screenshot, from funnel and entry to the core push and cleanup. Enter your army and spell counts to get recommendations checked against that inventory. With empty inventory fields, the model gives conditional advice. |
| **Live Battle and voice** | Mirror an authorized Android phone over USB and opt in to Gemini Live for spoken callouts and captions. The latest approved plan can provide context. Use the mute control or stop coaching while the local mirror stays available. |
| **AI Resource Monitor** | Choose Fixed or Adaptive sampling before coaching. Review cloud FPS, transmitted and skipped frames, token usage, remaining budget, quota events, and estimated cost when pricing is configured. |
| **Strategy Recovery** | See the original plan, checkpoint status, supporting observations, and validation history. The simulator demonstrates a checked hero-ability recommendation and a Critic-approved spell-free revision. Live coaching tracks locally recognized battle phases. |
| **Battle Intelligence** | Browse profile-scoped battle history, review known outcomes and prior recoveries, and save player feedback. Repeated evidence can inform future planning for the same profile. |
| **Replay** | Load a local recording or share a desktop window to inspect significant frame changes. Save a player-reviewed outcome and mark a synthetic recording as such. Video stays in the browser during replay review. |
| **Simulation** | Rehearse with synthetic actors, a timer, and a limited inventory. Step through a scenario, inject damage, cast the demo spell, and inspect the resulting decisions and checkpoints. |
| **Village** | Upload a Home Village screenshot to get Gemini-ranked upgrade priorities and readable balances. Confirm in-game costs and durations to schedule builders and lab research for the next 30 days. Enable Clan War League participation to protect heroes during an estimated monthly window. A training village is also available. |
| **Operations Log** | Follow the Scout, Tactician, Critic, and Chief Reviewer through proposals, revisions, validation results, and recorded stage timings. |

### Try it without a Clan War

1. Open **Simulation**, start **Low-health hero**, and select **Advance 5s**. The Recovery Monitor shows the health evidence and the validated ability recommendation.
2. Start **Sustained pressure** and select **Cast demo spell (1)** before anything else. The Critic checks a revised plan that omits the spent spell.
3. Open **Battle Intelligence** to review those synthetic sessions and save feedback.
4. Open **Replay** and load the [bundled motion test clip](frontend/tests/fixtures/recorded-frame-change.mp4) to see local frame-change detection. To test the real Scout integration, configure Gemini and upload a saved enemy-base screenshot.

### Test Gemini Live with a recording

With Gemini Live configured in the root `.env`, put a local gameplay clip under `.local` and run this from the repository root.

```powershell
.\.venv\Scripts\python.exe -m backend.replay_live_check .local\world-finals-einstein.mp4 --start 6 --seconds 17
```

The check sends sampled frames through the same Live coach used for Android, then prints captions, audio byte counts, and first-caption latency. It marks the clip as an active battle so you can test Live independently of USB and HUD recognition. Add `--fixed` to compare with fixed sampling. Choose uninterrupted gameplay and review captions against the footage to judge their accuracy. The [World Championship attack at 15:45](https://www.youtube.com/watch?v=_LFHls1cOcU&t=945s) is an example source. The clip stays local, and sampled frames go to Gemini.

## How it works

React and Tailwind CSS render the interface. FastAPI serves the built frontend and the API from the same address. SQLite stores local battle history and agent decisions.

```mermaid
flowchart LR
    A["Android phone"] --> B["Read-only ADB / scrcpy"]
    B --> C["Local preview and OCR"]
    C --> D["Scout image"]
    E["Uploaded screenshot"] --> D
    D --> F["Scout → Tactician → Critic → Reviewer"]
    C --> G["Adaptive sampling and quotas"]
    G --> H["Gemini Live"]
    H --> I["Browser audio and captions"]
    F --> J[("Local SQLite")]
    K["Simulation and replay reviews"] --> J
    J --> L["Battle Intelligence"]
    L --> F
```

| Component | How it is implemented |
| --- | --- |
| **Android capture** | ADB enumerates authorized devices. scrcpy supplies H.264 video over an ADB forward with device control disabled. If streaming fails, ADB screenshots keep the local preview available at a lower refresh rate. Local OCR and stability checks identify likely Scout views. The saved image retains the full frame. [Capture code](backend/app/mobile_capture.py) |
| **Planning and validation** | Gemini Scout extracts visible structure candidates. The Tactician proposes normalized map coordinates and conditional orders. The Critic checks declared quantities and cited evidence, and the Chief Reviewer verifies that approval matches the proposal and profile version. [Agent workflow](backend/app/agents/battle.py) · [Validation rules](backend/app/game/attack.py) |
| **Live coaching and budgets** | FastAPI relays Gemini audio, captions, and resource telemetry over a WebSocket. Adaptive sampling compares downsampled frames locally and targets 0.2, 0.5, or 1 FPS. It uses the freshest frame and aims to observe at least once every five seconds while a battle is recognized and fresh frames are available. Fixed mode targets 1 FPS. REST requests and Live sessions use separate limits, and Live can fall back to local mirroring when the quota or budget is reached. Usage receipts reconcile token estimates when the provider reports actual counts. [Live adapter](backend/app/mobile_live.py) · [Resource controls](backend/app/ai_resources.py) · [Usage accounting](backend/app/ai_usage.py) |
| **Recovery and experience** | Versioned simulation events drive checkpoint updates. The reaction policy checks hero ability availability, and the Critic validates changes to the remaining simulated plan. SQLite stores the original and revised plans, evidence, outcomes when known, feedback, and available usage data. The next Tactician request can receive a short summary of relevant patterns for that profile. Synthetic training history stays separate from live scouting history. [Recovery logic](backend/app/game/recovery.py) · [Battle memory](backend/app/battle_memory.py) |
| **Replay and village tools** | Replay samples frames using the browser's video and canvas APIs. Visual changes flag moments for human review. The village scheduler uses a synthetic upgrade catalog and deterministic checks for resources, prerequisites, and required heroes. [Replay](frontend/src/Monitor.tsx) · [Village scheduler](backend/app/game/upgrades.py) |

In a deterministic 600-frame test, Adaptive sampling sent **11 frames versus 30** in Fixed mode, a **63.3% reduction**. Both modes sampled both scripted motion bursts. The test measures frame selection. Actual token usage and callout latency depend on the model, network, and gameplay.

### What stays local

The app binds to localhost by default. SQLite stores structured observations and results. Raw screenshots, captured video, live audio, and Gemini credentials stay out of SQLite and Git. Selecting **Analyze screenshot** or starting Gemini Live sends the chosen image or sampled battle frames to Google.

The local server accepts loopback hosts and same-origin browser API and WebSocket requests. The app page loads its own scripts and fonts, and API responses use `Cache-Control: no-store`. Keep the server on loopback. A shared deployment needs separate authentication and access controls.

Live HUD recognition currently supports battle-phase tracking. Troop direction, traps, spell availability, and battle outcomes remain unknown unless supported by explicit observations. Gemini captions are conversational advice. The Recovery Monitor labels separately validated recommendations.

## Set up on Windows

### 1. Launch the app

Install **Python 3.12** and **Node.js 22.12 or newer**. Open the repository folder and double-click [Start_app.bat](Start_app.bat).

The launcher creates a virtual environment as needed, installs dependencies, builds the frontend, and opens [http://127.0.0.1:8345](http://127.0.0.1:8345/). Leave the terminal open while using the app. Press **Ctrl+C** to stop the server. Use Simulation, Village, or Replay while you set up Gemini and Android.

### 2. Enable Gemini scouting and coaching

Copy [`.env.example`](.env.example) to `.env` if you have not created one yet. Fill in these settings locally:

```dotenv
GEMINI_API_KEY=
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_LIVE_MODEL=gemini-3.8-live
```

The model IDs above are examples used during project testing. Confirm access and quotas in your own Google project. [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing)

Stop and relaunch the app after editing `.env`. Keep your key in that ignored file. The same template documents optional sampling thresholds, model quotas, concurrency, the per-battle token budget, and pricing. SQLite defaults to `.local/clash.sqlite3`. Use one backend process per database.

### 3. Connect Android over USB

1. Extract the [official Windows scrcpy release](https://github.com/Genymobile/scrcpy/blob/master/doc/windows.md) to `.local/android-tools/`, keeping the original release folder name. For a custom location, set `ADB_PATH`, `SCRCPY_SERVER`, and the matching `SCRCPY_VERSION` in `.env`.
2. Enable [USB debugging](https://developer.android.com/tools/adb) on your Android phone, plug in a data cable, and approve the computer on the unlocked screen.
3. In the War Room, choose **Scan USB**, then **Connect Android**. Open an enemy base from the War Map and hold the full base on screen. Use **I’m on the Scout screen** or manual capture if OCR misses it.
4. Choose **Start live coaching** when attacking. Keep the game HUD visible so the desktop app can recognize the battle.

If the phone is missing, try another data cable or check the [Android USB driver instructions](https://developer.android.com/studio/run/oem-usb). The app uses English Windows OCR when available and can also use Tesseract. Set `TESSERACT_PATH` in `.env` for a custom installation.

<details>
<summary>Manual startup and developer checks</summary>

Run these from the repository root in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8345
```

Open the [local API docs](http://127.0.0.1:8345/docs) for the HTTP endpoints. To use Vite with the API running on port 8345, set `$env:CLASH_DEV_API = 'http://127.0.0.1:8345'` and run `npm.cmd --prefix frontend run dev` in a second terminal.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
npm.cmd --prefix frontend run build
Push-Location frontend
npx.cmd playwright install chromium
npm.cmd test
Pop-Location
```

Set `$env:CLASH_E2E_CHANNEL = 'msedge'` before running the browser tests to use an installed Microsoft Edge. The suite isolates its SQLite data, mocks hardware and cloud boundaries, and scans all six workspaces against automated WCAG 2.2 AA rules. GitHub Actions also checks Python and npm dependencies for published advisories.

</details>

---

ClashCommand is an independent, advisory tool for Clash of Clans players. [Desktop design](https://www.figma.com/design/YvOYkK6C6K814H8UkeDx3D?node-id=5-28) · [Mobile design](https://www.figma.com/design/YvOYkK6C6K814H8UkeDx3D?node-id=5-59)
