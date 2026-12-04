# ClashCommand AI

ClashCommand is an independent Clash of Clans strategy companion. The War Room pairs one annotated screenshot with a read-only Android video feed. Scout, Tactician, Critic and Chief Reviewer generate and check the attack orders. Gemini Live can respond to sampled battle frames with spoken callouts and captions.

[Desktop War Room design](https://www.figma.com/design/YvOYkK6C6K814H8UkeDx3D?node-id=5-28) · [Mobile layout](https://www.figma.com/design/YvOYkK6C6K814H8UkeDx3D?node-id=5-59)

## Start on Windows

Install Python 3.12 and Node.js 22.12 or newer. Run from the repository root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

Open [the War Room](http://127.0.0.1:8000/) or [the local API docs](http://127.0.0.1:8000/docs). The app is designed for one operator on localhost. For frontend development, run `npm.cmd --prefix frontend run dev` in another terminal. Vite proxies the API and coaching WebSocket to port 8000 unless `CLASH_DEV_API` specifies a different local address.

## Set up Android and Gemini

1. Extract the [official scrcpy Windows release](https://github.com/Genymobile/scrcpy/blob/master/doc/windows.md) under `.local/android-tools/`, keeping the release folder name. ClashCommand finds its bundled ADB and matching scrcpy server there. An authorized ADB device can also send USB snapshots when scrcpy video is unavailable.
2. For a custom installation, copy `.env.example` to `.env` and set `ADB_PATH`, `SCRCPY_SERVER`, and the matching `SCRCPY_VERSION`. Absolute paths may use forward slashes.
3. Enable [Android USB debugging](https://developer.android.com/tools/adb), use a data cable, and accept the debugging prompt on the unlocked phone. If Windows still detects no ADB device, check the [Android USB driver instructions](https://developer.android.com/studio/run/oem-usb). Scout recognition uses installed Tesseract or built-in Windows OCR if available in English. Set `TESSERACT_PATH` if Tesseract is outside PATH.
4. Set `GEMINI_API_KEY` and `GEMINI_MODEL` for scouting, then set `GEMINI_LIVE_MODEL` to an audio-output Live model available to your Google project. A compatible model option is documented by Google. Restart the API after changing settings. [Gemini Live capabilities](https://aistudio.google.com/docs/live-api/capabilities)

Shell environment variables override `.env`. `GOOGLE_API_KEY` remains a compatibility fallback. `CLASH_DB_PATH` defaults to `.local/clash.sqlite3`. Use one API process per database.

## Use the War Room

1. Select **Scan USB** and **Connect Android**. Open Clash of Clans on the phone, go to the War Map, and tap Scout on the enemy base.
2. **Automatic screenshots** is on by default. Zoom out on the phone until the entire enemy base is visible. The Scout Board shows the captured image once a readable Scout view holds steady. If detection misses the Scout screen, select **I’m on the Scout screen** to arm one automatic capture. Confirm that the screenshot shows the whole base before selecting **Analyze screenshot**. You can also capture the live preview manually or upload a PNG or JPEG up to 5 MiB.
3. Select the numbered positions on the screenshot to match them to deployment or spell orders. Timings are estimates after the attack begins. If you enter army and spell quantities, the Critic checks the plan against those declared counts. Empty inventory fields produce conditional orders. **Reanalyze this base** explicitly overrides duplicate detection.
4. When your attack starts on the phone, select **Start live coaching**. The browser plays Gemini’s audio and shows captions in **Live Callouts**. The latest approved plan can provide context. Stop or disconnect at any time. A recognized battle completion ends coaching.

The phone stays under your control. The server uses `control=false` and does not connect a control socket. Scout frames retain the full decoded dimensions and are never cropped to the OCR regions. Raw screenshots, captured video, live audio, and credentials stay out of Git and SQLite. Opted-in scouting and coaching send frames to Google. SQLite retains structured scouting observations, attack orders, and the reviewed run history. Scoped desktop recording review remains available under **Replay**.

## Strategy recovery and battle memory

Open **Simulation** and advance **Low-health hero** once to see a validated ability recommendation. Start **Sustained pressure** and cast the demo spell before the first advance to trigger a Critic-checked spell-free revision. The Recovery Monitor shows the evidence and the active plan. These are synthetic scenarios.

**Battle Intelligence** keeps profile-scoped history and feedback in the local SQLite database. Simulation records include terminal outcomes when known. Replay can save a player-reviewed outcome without uploading the recording. Live coaching records the recognized start and end HUD and reported usage. Troop direction, traps, remaining spells, and victory remain unknown unless supported by evidence. Qualified history is summarized for the next Gemini Tactician request and synthetic training stays separate from live scouting history.

## Verify

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
npm.cmd --prefix frontend run build
Push-Location frontend
npx.cmd playwright install chromium
npm.cmd test
Pop-Location
```

On Windows, set `$env:CLASH_E2E_CHANNEL = 'msedge'` to use installed Microsoft Edge. The browser tests isolate SQLite and mock the hardware and Gemini boundaries. The MP4 under `frontend/tests/fixtures` is a generated motion fixture for regression testing.

## Current limits

- Coverage is player-confirmed. Local screen recognition relies on readable HUD text and stability checks. Duplicate detection compares recent frame appearance, so a substantial camera change can require manual review.
- Gemini Live uses the locally recognized battle HUD to start or pause cloud frames. Install English OCR and keep the battle HUD visible. Adaptive sampling targets 0.2, 0.5, or 1 FPS and tries to keep gaps below five seconds while fresh frames are available. Fixed mode targets 1 FPS on the same eligible feed. Choose the mode before starting coaching. The monitor compares both selectors locally without extra model calls. Pixel change measures motion only.
- Configure per-model REST and Live quotas, local concurrency, the Live battle token budget, and USD pricing in `.env.example`. Live RPM and daily limits count connections, while frame reservations count toward Live TPM and the battle budget. Counters and circuit state are process-local. The budget starts a new allocation when another battle is detected on the same mirror. Actual provider receipts may exceed a reservation. Unreported usage remains an estimate and cost excludes unconfigured or separately billed charges.
- The deterministic 600-frame replay sends 30 fixed and 11 adaptive frames. Both sample both scripted motion bursts. This checks frame selection, with no provider calls or game-event detection.
- The Critic verifies visible evidence, declared quantities, and bounded annotation data. The plan does not contain verified game balance data and spell timings are advisory. The **Village** and **Simulation** workspaces still use clearly identified synthetic inputs.
- Local USB capture works independently of Gemini. The USB snapshot preview updates more slowly than scrcpy video.
