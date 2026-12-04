import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter

from .contracts.game import PlayerProfile, VillageState
from .contracts.runs import EventsPage, RunCreated, RunRequest, RunView
from .db import RecordNotFound, SqliteStore

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT_FIXTURES = ROOT / "contracts" / "examples" / "snapshots.json"


def create_app(database_path: Path | None = None) -> FastAPI:
    path = database_path if database_path is not None else Path(
        os.environ.get("CLASH_DB_PATH", str(ROOT / ".local" / "clash.sqlite3"))
    )
    store = SqliteStore(path)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        store.initialize()
        fixtures = TypeAdapter(list[PlayerProfile | VillageState]).validate_json(
            SNAPSHOT_FIXTURES.read_text(encoding="utf-8")
        )
        for fixture in fixtures:
            store.save_snapshot(fixture)
        yield

    app = FastAPI(title="ClashCommand AI", version="1.0", lifespan=lifespan)

    @app.exception_handler(RecordNotFound)
    def not_found(_: Request, exc: RecordNotFound) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"detail": {"code": "NOT_FOUND", "message": f"No record for ID {exc.args[0]}"}},
        )

    @app.get("/api/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/v1/profiles/{snapshot_id}")
    def get_profile(snapshot_id: str, version: Annotated[int | None, Query(ge=1)] = None) -> PlayerProfile:
        return store.get_profile(snapshot_id, version)

    @app.get("/api/v1/villages/{snapshot_id}")
    def get_village(snapshot_id: str, version: Annotated[int | None, Query(ge=1)] = None) -> VillageState:
        return store.get_village(snapshot_id, version)

    @app.post("/api/v1/runs", status_code=202, responses={503: {"description": "Runner unavailable"}})
    def submit_run(request: RunRequest) -> RunCreated:
        raise HTTPException(
            status_code=503,
            detail={"code": "RUNNER_NOT_READY", "message": f"The {request.kind} workflow is not wired yet."},
        )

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

    return app


app = create_app()
