import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .contracts.game import PlayerProfile, SnapshotRef, VillageState
from .contracts.runs import (
    AgentEvent,
    EventDetails,
    EventsPage,
    RunCreated,
    RunDashboard,
    RunError,
    RunInput,
    RunKind,
    RunRequest,
    RunResult,
    RunView,
    TerminalStatus,
    ValidationResult,
)

SCHEMA_VERSION = 1
SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    kind TEXT NOT NULL CHECK (kind IN ('battle', 'village')),
    id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK (version >= 1),
    payload TEXT NOT NULL,
    PRIMARY KEY (kind, id, version)
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY NOT NULL,
    request TEXT NOT NULL,
    view TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_events (
    run_id TEXT NOT NULL REFERENCES runs(id),
    seq INTEGER NOT NULL CHECK (seq >= 1),
    payload TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
"""


class RecordNotFound(LookupError):
    pass


class StaleSnapshot(ValueError):
    def __init__(self, current_version: int):
        super().__init__(f"Current snapshot version is {current_version}")
        self.current_version = current_version


class RunStateError(ValueError):
    pass


class SqliteStore:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in SCHEMA.strip().split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            elif version != SCHEMA_VERSION:
                raise RuntimeError(f"Unsupported database schema version {version}")

    def save_snapshot(self, snapshot: PlayerProfile | VillageState) -> None:
        kind = "battle" if isinstance(snapshot, PlayerProfile) else "village"
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT payload FROM snapshots WHERE kind = ? AND id = ? AND version = ?",
                (kind, snapshot.id, snapshot.version),
            ).fetchone()
            if existing is not None:
                if type(snapshot).model_validate_json(existing[0]) != snapshot:
                    raise ValueError("Snapshot versions are immutable. Save a new version.")
                return
            db.execute(
                "INSERT INTO snapshots (kind, id, version, payload) VALUES (?, ?, ?, ?)",
                (kind, snapshot.id, snapshot.version, snapshot.model_dump_json()),
            )

    def fail_interrupted_runs(self) -> None:
        """The demo uses one API process per database, so in-flight runs at startup were interrupted."""
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT view FROM runs WHERE json_extract(view, '$.status') IN ('queued', 'running')")
            for row in rows.fetchall():
                view = RunView.model_validate_json(row[0])
                finished = RunView(**(view.model_dump() | {"status": "failed", "error": RunError(
                    code="RUN_INTERRUPTED", message="The API restarted before the workflow finished. Start a new run.",
                )}))
                self._write_run(db, finished, EventDetails(
                    stage="runner", kind="run_finished", data={"status": "failed", "code": "RUN_INTERRUPTED"},
                ))

    def get_profile(self, snapshot_id: str, version: int | None = None) -> PlayerProfile:
        return PlayerProfile.model_validate_json(self._get_snapshot("battle", snapshot_id, version))

    def get_village(self, snapshot_id: str, version: int | None = None) -> VillageState:
        return VillageState.model_validate_json(self._get_snapshot("village", snapshot_id, version))

    def _get_snapshot(self, kind: RunKind, snapshot_id: str, version: int | None) -> str:
        with self._connection() as db:
            if version is None:
                return self._latest_snapshot(db, kind, snapshot_id)[1]
            row = db.execute(
                "SELECT payload FROM snapshots WHERE kind = ? AND id = ? AND version = ?",
                (kind, snapshot_id, version),
            ).fetchone()
            if row is None:
                raise RecordNotFound(snapshot_id)
            return row[0]

    @staticmethod
    def _latest_snapshot(db: sqlite3.Connection, kind: RunKind, snapshot_id: str) -> tuple[int, str]:
        row = db.execute(
            "SELECT version, payload FROM snapshots WHERE kind = ? AND id = ? "
            "ORDER BY version DESC LIMIT 1",
            (kind, snapshot_id),
        ).fetchone()
        if row is None:
            raise RecordNotFound(snapshot_id)
        return row[0], row[1]

    def create_run(self, request: RunRequest, catalog_version: str) -> RunCreated:
        ref: SnapshotRef = request.profile if request.kind == "battle" else request.village
        view = RunView(
            run_id=uuid4().hex,
            kind=request.kind,
            mode=request.mode,
            status="queued",
            input=RunInput(id=ref.id, version=ref.version, catalog_version=catalog_version),
        )
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            current_version, _ = self._latest_snapshot(db, request.kind, ref.id)
            if current_version != ref.version:
                raise StaleSnapshot(current_version)
            db.execute(
                "INSERT INTO runs (id, request, view) VALUES (?, ?, ?)",
                (view.run_id, request.model_dump_json(), view.model_dump_json()),
            )
            self._append_event(db, view.run_id, EventDetails(stage="runner", kind="run_queued"))
        return RunCreated(run_id=view.run_id)

    def recent_runs(self, limit: int) -> list[RunView]:
        with self._connection() as db:
            return [RunView.model_validate_json(row[0]) for row in db.execute(
                "SELECT view FROM runs ORDER BY rowid DESC LIMIT ?", (limit,),
            )]

    def get_run(self, run_id: str) -> RunView:
        with self._connection() as db:
            return self._read_run(db, run_id)

    @staticmethod
    def _read_run(db: sqlite3.Connection, run_id: str) -> RunView:
        row = db.execute("SELECT view FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise RecordNotFound(run_id)
        return RunView.model_validate_json(row[0])

    def start_run(self, run_id: str) -> None:
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            view = self._read_run(db, run_id)
            if view.status != "queued":
                raise RunStateError("Only a queued run can start")
            view.status = "running"
            self._write_run(db, view, EventDetails(stage="runner", kind="run_started"))

    def append_event(self, run_id: str, details: EventDetails) -> AgentEvent:
        if details.kind in {"run_queued", "run_started", "run_finished"}:
            raise RunStateError("Lifecycle events are written with their state transitions")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._read_run(db, run_id).status != "running":
                raise RunStateError("Only a running run can log progress")
            return self._append_event(db, run_id, details)

    def finish_run(
        self,
        run_id: str,
        status: TerminalStatus,
        *,
        result: RunResult | None = None,
        error: RunError | None = None,
        validation: ValidationResult | None = None,
    ) -> None:
        if status not in {"approved", "rejected", "needs_input", "failed"}:
            raise RunStateError("A finished run must have a terminal status")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            view = self._read_run(db, run_id)
            if view.status != "running":
                raise RunStateError("Only a running run can finish")
            finished = RunView(**(view.model_dump() | {"status": status, "result": result, "error": error}))
            if status == "approved" and (
                result is None
                or validation is None
                or not validation.passed
                or validation.proposal_id != result.proposal_id
                or validation.input_version != view.input.version
            ):
                raise RunStateError("Approval requires passing validation for the proposal and snapshot")
            details = EventDetails(stage="runner", kind="run_finished", data={"status": status})
            if error is not None:
                details.data["code"] = error.code
            self._write_run(db, finished, details)

    def _write_run(self, db: sqlite3.Connection, view: RunView, details: EventDetails) -> None:
        db.execute("UPDATE runs SET view = ? WHERE id = ?", (view.model_dump_json(), view.run_id))
        self._append_event(db, view.run_id, details)

    @staticmethod
    def _append_event(db: sqlite3.Connection, run_id: str, details: EventDetails) -> AgentEvent:
        seq = db.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 FROM agent_events WHERE run_id = ?", (run_id,)
        ).fetchone()[0]
        event = AgentEvent(**details.model_dump(), run_id=run_id, seq=seq, at=datetime.now(timezone.utc))
        db.execute(
            "INSERT INTO agent_events (run_id, seq, payload) VALUES (?, ?, ?)",
            (run_id, seq, event.model_dump_json()),
        )
        return event

    def get_events(self, run_id: str, after: int, limit: int) -> EventsPage:
        with self._connection() as db:
            self._read_run(db, run_id)
            return self._read_event_page(db, run_id, after, limit)

    def get_dashboard(self, run_id: str, after: int, limit: int) -> RunDashboard:
        with self._connection() as db:
            db.execute("BEGIN")
            run = self._read_run(db, run_id)
            rows = db.execute(
                """SELECT payload FROM agent_events WHERE run_id = ? AND seq IN (
                    SELECT MAX(seq) FROM agent_events WHERE run_id = ?
                    GROUP BY json_extract(payload, '$.stage'), json_extract(payload, '$.kind')
                ) ORDER BY seq""",
                (run_id, run_id),
            ).fetchall()
            return RunDashboard(
                run=run, panel_events=[AgentEvent.model_validate_json(row[0]) for row in rows],
                activity=self._read_event_page(db, run_id, after, limit),
            )

    @staticmethod
    def _read_event_page(db: sqlite3.Connection, run_id: str, after: int, limit: int) -> EventsPage:
        rows = db.execute(
            "SELECT payload FROM agent_events WHERE run_id = ? AND seq > ? ORDER BY seq LIMIT ?",
            (run_id, after, limit),
        ).fetchall()
        events = [AgentEvent.model_validate_json(row[0]) for row in rows]
        return EventsPage(events=events, next_after=events[-1].seq if events else after)
