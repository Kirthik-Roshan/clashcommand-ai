import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Annotated

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter

from .agents.battle import run_battle
from .agents.battle_fixture import BATTLE_FIXTURE_ID, BattleFixture, load_battle_fixture
from .agents.gemini import GeminiScout
from .agents.village import run_fixture_village
from .game.catalog import UpgradeCatalog, load_fixture_upgrade_catalog
from .game.simulation import (
    SimulationFinished, SimulationStep, SimulationStore, SimulationView, StaleSimulation, load_fixture_simulation,
)
from .contracts.game import PlayerProfile, VillageState
from .contracts.runs import EventsPage, RunCreated, RunDashboard, RunView
from .db import RecordNotFound, SqliteStore, StaleSnapshot
from .submission import RunSubmission, check_screenshot, parse_submission, request_adapter

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_FIXTURES = ROOT / "contracts" / "examples" / "snapshots.json"
RUN_REQUEST_SCHEMA = request_adapter.json_schema(ref_template="#/components/schemas/{model}")
RUN_REQUEST_MODELS = RUN_REQUEST_SCHEMA.pop("$defs")


def create_app(database_path: Path | None = None) -> FastAPI:
    path = database_path if database_path is not None else Path(
        os.environ.get("CLASH_DB_PATH", str(ROOT / ".local" / "clash.sqlite3"))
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
        key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        model = os.environ.get("GEMINI_MODEL")
        application.state.scout = GeminiScout(key, model) if key and model else None
        store.fail_interrupted_runs()
        yield

    app = FastAPI(title="ClashCommand AI", version="1.0", lifespan=lifespan)

    @app.exception_handler(RecordNotFound)
    def not_found(_: Request, exc: RecordNotFound) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"detail": {"code": "NOT_FOUND", "message": f"No record for ID {exc.args[0]}"}},
        )

    @app.exception_handler(StaleSnapshot)
    def stale_snapshot(_: Request, exc: StaleSnapshot) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": {
            "code": "STALE_SNAPSHOT", "message": str(exc), "current_version": exc.current_version,
        }})

    @app.get("/api/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/v1/simulations", status_code=201)
    def create_simulation(http_request: Request) -> SimulationView:
        return http_request.app.state.simulations.create()

    @app.get("/api/v1/simulations/{simulation_id}")
    def get_simulation(simulation_id: str, http_request: Request) -> SimulationView:
        try:
            return http_request.app.state.simulations.get(simulation_id)
        except KeyError:
            raise RecordNotFound(simulation_id) from None

    @app.post("/api/v1/simulations/{simulation_id}/step")
    def step_simulation(simulation_id: str, step: SimulationStep, http_request: Request) -> SimulationView:
        try:
            return http_request.app.state.simulations.step(simulation_id, step.expected_version)
        except KeyError:
            raise RecordNotFound(simulation_id) from None
        except StaleSimulation as exc:
            raise HTTPException(status_code=409, detail={
                "code": "STALE_SIMULATION", "current_version": exc.current_version,
            }) from None
        except SimulationFinished:
            raise HTTPException(status_code=409, detail={"code": "SIMULATION_FINISHED"}) from None

    @app.get("/api/v1/profiles/{snapshot_id}")
    def get_profile(snapshot_id: str, version: Annotated[int | None, Query(ge=1)] = None) -> PlayerProfile:
        return store.get_profile(snapshot_id, version)

    @app.get("/api/v1/villages/{snapshot_id}")
    def get_village(snapshot_id: str, version: Annotated[int | None, Query(ge=1)] = None) -> VillageState:
        return store.get_village(snapshot_id, version)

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
            tasks.add_task(run_fixture_village, store, created.run_id, catalog)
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
        scout: GeminiScout | None = http_request.app.state.scout
        if scout is None:
            raise HTTPException(status_code=503, detail={
                "code": "GEMINI_NOT_CONFIGURED", "message": "Set GEMINI_API_KEY and GEMINI_MODEL before starting the API.",
            })
        check_screenshot(screenshot)
        created = store.create_run(request, fixture.catalog.version)
        tasks.add_task(run_battle, store, created.run_id, fixture,
                       partial(scout.inspect, screenshot.content, screenshot.media_type))
        return created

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
