import asyncio
import json
import os
from datetime import datetime, timezone
from uuid import uuid4
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Annotated, Literal

from dotenv import dotenv_values
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import TypeAdapter
from starlette.concurrency import run_in_threadpool

from .battle_memory import BattleExperience, BattleFeedback, BattleSource, ReplayReview, experience_patterns
from .browser_security import BrowserSecurity
from .ai_resources import ResourceManager
from .agents.battle import run_battle
from .agents.battle_fixture import BATTLE_FIXTURE_ID, BattleFixture, load_battle_fixture
from .agents.gemini import GeminiScout, GeminiScoutError
from .agents.village import run_village
from .game.attack import validate_attack
from .game.recovery import checkpoints
from .game.catalog import UpgradeCatalog, load_fixture_upgrade_catalog
from .game.simulation import (
    SimulationFinished, SimulationStep, SimulationStore, SimulationView, SpellUnavailable, StaleSimulation, load_fixture_simulation,
)
from .contracts.game import PlayerProfile, VillageState
from .contracts.runs import AttackPlan, BattleInventory, BattleProposal, BattleResult, BattleRunRequest, EventsPage, RunCreated, RunDashboard, RunView, VillageRunRequest
from .demo_setup import DemoArmySettings, DemoVillageSettings
from .db import RecordNotFound, SqliteStore, StaleSnapshot
from .mobile_api import router as mobile_router
from .mobile_capture import AndroidMirror, CaptureSettings, find_android_tools
from .mobile_live import LiveCoach
from .live_sampling import SamplingSettings
from .submission import RunSubmission, Screenshot, check_screenshot, parse_submission, read_screenshot, request_adapter
from .village_planning import VillagePlanningInput, VillageReading

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend" / "dist"
SNAPSHOT_FIXTURES = ROOT / "contracts" / "examples" / "snapshots.json"
RUN_REQUEST_SCHEMA = request_adapter.json_schema(ref_template="#/components/schemas/{model}")
RUN_REQUEST_MODELS = RUN_REQUEST_SCHEMA.pop("$defs")


def create_app(database_path: Path | None = None) -> FastAPI:
    settings = dotenv_values(ROOT / ".env")

    def setting(name: str, default: str = "") -> str:
        return os.environ.get(name, settings.get(name) or default)

    path = database_path if database_path is not None else Path(
        setting("CLASH_DB_PATH", str(ROOT / ".local" / "clash.sqlite3"))
    )
    store = SqliteStore(path)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        store.initialize()
        fixtures = TypeAdapter(list[PlayerProfile | VillageState]).validate_json(
            SNAPSHOT_FIXTURES.read_text(encoding="utf-8")
        )
        for fixture in fixtures:
            store.save_snapshot(fixture)
        application.state.battle_fixture = load_battle_fixture()
        application.state.village_catalog = load_fixture_upgrade_catalog()
        application.state.simulations = SimulationStore(load_fixture_simulation())
        key = setting("GEMINI_API_KEY") or setting("GOOGLE_API_KEY")
        model = setting("GEMINI_MODEL")
        resources = ResourceManager(json.loads(setting("GEMINI_MODEL_LIMITS", "{}")),
                                    int(setting("GEMINI_REST_SLOTS", "2")), int(setting("GEMINI_LIVE_SLOTS", "1")),
                                    pricing=json.loads(setting("GEMINI_MODEL_PRICING", "{}")))
        application.state.resources = resources
        application.state.scout_model = model if key and model else None
        application.state.scout = GeminiScout(key, model, resources) if key and model else None
        live_model = setting("GEMINI_LIVE_MODEL")
        sampling = SamplingSettings(*(float(setting(name, default)) for name, default in (
            ("LIVE_DUPLICATE_THRESHOLD", "1"), ("LIVE_NORMAL_THRESHOLD", "4"), ("LIVE_HIGH_THRESHOLD", "12"),
        )))
        application.state.live_coach = LiveCoach(key, live_model, sampling, resources,
            int(setting("LIVE_BATTLE_TOKEN_BUDGET", "0")), int(setting("LIVE_FRAME_TOKEN_ESTIMATE", "256")),
            int(setting("LIVE_TURN_TOKEN_RESERVE", "256")), setting("LIVE_USAGE_CUMULATIVE", "0") == "1") if key and live_model else None
        adb, server, version = find_android_tools(ROOT, setting("ADB_PATH"), setting("SCRCPY_SERVER"), setting("SCRCPY_VERSION"))
        application.state.mobile = AndroidMirror(CaptureSettings(
            adb=adb, server=server, server_version=version, tesseract=setting("TESSERACT_PATH", "tesseract"),
            ocr_language=setting("SCOUT_OCR_LANGUAGE", "eng"),
            stable_seconds=float(setting("SCOUT_STABLE_SECONDS", "1.2")),
            motion_limit=float(setting("SCOUT_MOTION_LIMIT", "3.0")),
            sharpness_floor=float(setting("SCOUT_SHARPNESS_FLOOR", "25")),
            cooldown=float(setting("SCOUT_CAPTURE_COOLDOWN", "10")),
        ))
        store.fail_interrupted_runs()
        try:
            yield
        finally:
            await asyncio.to_thread(application.state.mobile.close)

    app = FastAPI(
        title="ClashCommand AI", version="1.0", lifespan=lifespan,
        # The demo records workflow events and timings in its own local store.
        telemetry={"tracing": False, "metrics": False, "logs": False},
    )
    app.add_middleware(BrowserSecurity, allow_test_host=database_path is not None)

    app.include_router(mobile_router)
    app.state.get_run = store.get_run

    def queue_scout(request: BattleRunRequest, screenshot: Screenshot, tasks: BackgroundTasks, application: FastAPI) -> RunCreated:
        scout: GeminiScout | None = application.state.scout
        if scout is None:
            raise HTTPException(status_code=503, detail={
                "code": "GEMINI_NOT_CONFIGURED", "message": "Set GEMINI_API_KEY and GEMINI_MODEL before starting the API.",
            })
        inventory = None
        strategist = None
        if request.strategy == "advisory":
            inventory = request.inventory or BattleInventory()
            strategist = partial(scout.advise, screenshot.content, screenshot.media_type, inventory,
                                  history=store.planning_history(request.profile.id, "live"))
        elif request.strategy == "gemini":
            strategist = partial(scout.propose, history=store.planning_history(request.profile.id, "simulation"))
        check_screenshot(screenshot)
        fixture: BattleFixture = application.state.battle_fixture
        version = fixture.catalog.version if inventory is None else "declared-inventory-v1"
        created = store.create_run(request, version)
        tasks.add_task(run_battle, store, created.run_id, fixture,
                       partial(scout.inspect, screenshot.content, screenshot.media_type), strategist, inventory)
        return created

    app.state.queue_scout = queue_scout
    app.state.battle_store = store
    built = (FRONTEND / "assets").is_dir()
    if built:
        app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    def war_room() -> FileResponse:
        page = FRONTEND / "index.html"
        if not built or not page.is_file():
            raise HTTPException(status_code=503, detail="Build the frontend with npm run build or open the Vite dev server.")
        return FileResponse(page, headers={"Cache-Control": "no-cache"})

    @app.get("/api/v1/config")
    def configuration(http_request: Request) -> dict[str, bool]:
        return {"gemini_configured": http_request.app.state.scout is not None}

    @app.get("/api/v1/resource-usage")
    def resource_usage(http_request: Request) -> dict:
        state = http_request.app.state
        return {"rest": state.resources.rest_snapshot(),
                "limiter": state.resources.status("rest", state.scout_model) if state.scout_model else None}

    @app.get("/api/v1/runs")
    def recent_runs(limit: Annotated[int, Query(ge=1, le=50)] = 12) -> list[RunView]:
        return store.recent_runs(limit)

    @app.post("/api/v1/demo/profiles", status_code=201)
    def create_demo_profile(settings: DemoArmySettings) -> PlayerProfile:
        profile = settings.snapshot(store.get_profile("profile-01", 1))
        store.save_snapshot(profile)
        return profile

    @app.post("/api/v1/demo/villages", status_code=201)
    def create_demo_village(settings: DemoVillageSettings) -> VillageState:
        try:
            village = settings.snapshot(store.get_village("village-01", 1))
        except ValueError:
            raise HTTPException(status_code=422, detail={
                "code": "INVALID_DEMO_VILLAGE", "message": "Choose valid training upgrades and a consistent war window.",
            }) from None
        store.save_snapshot(village)
        return village

    @app.exception_handler(RecordNotFound)
    def not_found(_: Request, exc: RecordNotFound) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"detail": {"code": "NOT_FOUND", "message": f"No record for ID {exc.args[0]}"}},
        )

    @app.exception_handler(RequestValidationError)
    def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{"loc": issue["loc"], "msg": issue["msg"], "type": issue["type"]} for issue in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    @app.exception_handler(StaleSnapshot)
    def stale_snapshot(_: Request, exc: StaleSnapshot) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": {
            "code": "STALE_SNAPSHOT", "message": str(exc), "current_version": exc.current_version,
        }})

    @app.get("/api/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/v1/simulations", status_code=201)
    def create_simulation(
        http_request: Request, scenario: Literal["low-hero-health", "sustained-pressure"] = "low-hero-health",
        policy_run_id: str | None = None,
    ) -> SimulationView:
        policy = None
        fixture = http_request.app.state.battle_fixture
        profile = store.get_profile("profile-01", 1)
        observations = fixture.observations
        plan = AttackPlan(army={"demo-troop": 1}, spells={"demo-spell": 1}, hero_ids=["demo-hero"],
                          entry=fixture.initial_plan.entry, callouts=[])
        if policy_run_id:
            run = store.get_run(policy_run_id)
            result = run.result
            if not isinstance(result, BattleResult) or result.contingency is None:
                raise HTTPException(status_code=422, detail={
                    "code": "POLICY_UNAVAILABLE", "message": "Choose an approved battle run with a demo hero policy.",
                })
            policy = result.contingency
            profile = store.get_profile(run.input.id, run.input.version)
            observations = result.observations
            plan = result.plan

        def critic(candidate):
            proposal = BattleProposal(id=uuid4().hex, run_id=policy_run_id or "simulation-recovery", kind="battle",
                                      attempt=1, input_version=profile.version, created_at=datetime.now(timezone.utc),
                                      plan=candidate)
            return validate_attack(proposal, profile, observations, fixture.catalog)

        view = http_request.app.state.simulations.create(scenario, policy, plan, critic)
        store.save_battle_experience(BattleExperience(id=view.state.id, profile_id=profile.id, source="simulation",
                                                       observation_source="seeded simulator", synthetic=True, recovery=view.recovery))
        return view

    @app.delete("/api/v1/simulations/{simulation_id}", status_code=204)
    def stop_simulation(simulation_id: str, http_request: Request) -> Response:
        http_request.app.state.simulations.remove(simulation_id)
        return Response(status_code=204)

    @app.get("/api/v1/simulations/{simulation_id}")
    def get_simulation(simulation_id: str, http_request: Request) -> SimulationView:
        try:
            return http_request.app.state.simulations.get(simulation_id)
        except KeyError:
            raise RecordNotFound(simulation_id) from None

    @app.post("/api/v1/simulations/{simulation_id}/step")
    def step_simulation(simulation_id: str, step: SimulationStep, http_request: Request) -> SimulationView:
        try:
            view = http_request.app.state.simulations.step(
                simulation_id, step.expected_version, step.auto_decide, step.inject_damage, step.cast_spell,
            )
            previous = store.simulation_experience(simulation_id)
            outcome = None
            if view.finished:
                defense = next(unit for unit in view.field if unit.role == "defense")
                hero = next(unit for unit in view.field if unit.role == "hero")
                outcome = "Defense defeated" if defense.hp == 0 else "Hero eliminated" if hero.hp == 0 else "Time expired"
            store.save_battle_experience(previous.model_copy(update={
                "recovery": view.recovery, "updated_at": datetime.now(timezone.utc), "outcome": outcome,
                "latency_ms": view.decision_ms if view.decision_ms is not None else previous.latency_ms,
                "state_version": view.state.version,
            }))
            return view
        except KeyError:
            raise RecordNotFound(simulation_id) from None
        except StaleSimulation as exc:
            raise HTTPException(status_code=409, detail={
                "code": "STALE_SIMULATION", "current_version": exc.current_version,
            }) from None
        except SpellUnavailable:
            raise HTTPException(status_code=409, detail={
                "code": "SPELL_UNAVAILABLE", "message": "The simulation spell has already been spent.",
            }) from None
        except SimulationFinished:
            raise HTTPException(status_code=409, detail={"code": "SIMULATION_FINISHED", "message": "Reset to start another session."}) from None

    @app.get("/api/v1/battle-memory/{profile_id}")
    def battle_memory(profile_id: str, source: BattleSource | None = None) -> dict:
        store.get_profile(profile_id)
        records = store.battle_history(profile_id, source)
        # Keep synthetic training patterns separate from field experiences.
        return {"battles": records, "patterns": {
            kind: experience_patterns([record for record in records if record.source == kind])
            for kind in ("live", "replay", "simulation")
        }}

    @app.post("/api/v1/battle-memory/{profile_id}/replays", status_code=201)
    def save_replay_review(profile_id: str, review: ReplayReview) -> BattleExperience:
        store.get_profile(profile_id)
        plan = None
        if review.run_id:
            run = store.get_run(review.run_id)
            if run.input.id != profile_id or run.status != "approved" or not isinstance(run.result, BattleResult):
                raise HTTPException(status_code=422, detail="Choose an approved attack plan for this profile.")
            plan = run.result.plan
        record = BattleExperience(id=uuid4().hex, profile_id=profile_id, source="replay",
                                  observation_source="player-reviewed replay", synthetic=review.synthetic,
                                  recovery=checkpoints(plan), outcome=review.outcome)
        store.save_battle_experience(record)
        return record

    @app.put("/api/v1/battle-memory/{profile_id}/{battle_id}/feedback")
    def battle_feedback(profile_id: str, battle_id: str, feedback: BattleFeedback) -> BattleExperience:
        return store.save_battle_feedback(profile_id, battle_id, feedback.note)

    @app.get("/api/v1/profiles/{snapshot_id}")
    def get_profile(snapshot_id: str, version: Annotated[int | None, Query(ge=1)] = None) -> PlayerProfile:
        return store.get_profile(snapshot_id, version)

    @app.get("/api/v1/villages/{snapshot_id}")
    def get_village(snapshot_id: str, version: Annotated[int | None, Query(ge=1)] = None) -> VillageState:
        return store.get_village(snapshot_id, version)

    @app.post("/api/v1/villages/analyze")
    async def analyze_village(http_request: Request) -> VillageReading:
        image = await read_screenshot(http_request)
        await run_in_threadpool(check_screenshot, image)
        scout: GeminiScout | None = http_request.app.state.scout
        if scout is None:
            raise HTTPException(status_code=503, detail={
                "code": "GEMINI_NOT_CONFIGURED", "message": "Configure Gemini for screenshot analysis, or enter upgrade details manually.",
            })
        try:
            reading = await run_in_threadpool(scout.inspect_village, image.content, image.media_type)
        except GeminiScoutError as exc:
            status = 429 if exc.code == "MODEL_RATE_LIMITED" else 502
            raise HTTPException(status_code=status, detail={"code": exc.code, "message": str(exc)}) from None
        if not reading.home_village:
            raise HTTPException(status_code=422, detail={
                "code": "HOME_VILLAGE_REQUIRED", "message": "Use a screenshot of your Home Village with the resource bars visible.",
            })
        return reading

    @app.post("/api/v1/villages/plans", status_code=202)
    def plan_village(settings: VillagePlanningInput, tasks: BackgroundTasks) -> dict:
        village, catalog = settings.snapshot(datetime.now(timezone.utc))
        store.save_snapshot(village)
        request = VillageRunRequest(kind="village", mode="manual", village=village)
        created = store.create_run(request, catalog.version)
        tasks.add_task(run_village, store, created.run_id, catalog)
        return {"run_id": created.run_id, "village": village}

    @app.post(
        "/api/v1/runs", status_code=202,
        openapi_extra={"requestBody": {"required": True, "content": {
            "application/json": {"schema": RUN_REQUEST_SCHEMA, "example": {
                "kind": "battle", "mode": "fixture", "fixture_id": "battle-01",
                "profile": {"id": "profile-01", "version": 1},
            }},
            "multipart/form-data": {"schema": {
                "type": "object", "required": ["request", "image"], "properties": {
                    "request": {"type": "string", "description": "Gemini battle request metadata as JSON"},
                    "image": {"type": "string", "format": "binary"},
                },
            }},
        }}},
        responses={
            404: {"description": "Unknown fixture or snapshot"}, 409: {"description": "Stale snapshot version"},
            413: {"description": "Upload exceeds size limit"}, 415: {"description": "Unsupported format"},
            422: {"description": "Invalid run metadata or screenshot"},
            503: {"description": "Runner unavailable for this mode or kind"},
        },
    )
    def submit_run(submission: Annotated[RunSubmission, Depends(parse_submission)],
                   tasks: BackgroundTasks, http_request: Request) -> RunCreated:
        request = submission.request
        if request.kind == "village":
            if request.mode != "fixture":
                raise HTTPException(status_code=503, detail={
                    "code": "RUNNER_NOT_READY", "message": "Use fixture mode for village runs.",
                })
            catalog: UpgradeCatalog = http_request.app.state.village_catalog
            created = store.create_run(request, catalog.version)
            tasks.add_task(run_village, store, created.run_id, catalog)
            return created

        fixture: BattleFixture = http_request.app.state.battle_fixture
        if request.mode == "fixture":
            if request.fixture_id != BATTLE_FIXTURE_ID:
                raise RecordNotFound(request.fixture_id)
            created = store.create_run(request, fixture.catalog.version)
            tasks.add_task(run_battle, store, created.run_id, fixture)
            return created

        screenshot = submission.screenshot
        if screenshot is None:
            raise HTTPException(status_code=422, detail={
                "code": "IMAGE_REQUIRED", "message": "Send Gemini battle metadata and an image as multipart form data.",
            })
        return queue_scout(request, screenshot, tasks, http_request.app)

    @app.get("/api/v1/runs/{run_id}")
    def get_run(run_id: str) -> RunView:
        return store.get_run(run_id)

    @app.get("/api/v1/runs/{run_id}/events")
    def get_events(
        run_id: str,
        after: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 100,
    ) -> EventsPage:
        return store.get_events(run_id, after, limit)

    @app.get("/api/v1/runs/{run_id}/dashboard")
    def get_dashboard(
        run_id: str,
        after: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
    ) -> RunDashboard:
        return store.get_dashboard(run_id, after, limit)

    default_openapi = app.openapi

    def openapi() -> dict:
        schema = default_openapi()
        schema["components"]["schemas"].update(RUN_REQUEST_MODELS)
        return schema

    app.openapi = openapi
    return app


app = create_app()
