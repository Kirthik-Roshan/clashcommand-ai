import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient
from pydantic import TypeAdapter, ValidationError

from backend.app.contracts.game import AgentAction, BuildingObservation, VillageState
from backend.app.contracts.runs import (
    EventDetails,
    EventsPage,
    RunCreated,
    RunRequest,
    RunView,
    ValidationResult,
)
from backend.app.db import RunStateError, SqliteStore, StaleSnapshot
from backend.app.main import create_app

EXAMPLES = Path(__file__).resolve().parents[2] / "contracts" / "examples"


def example(name: str) -> dict:
    return json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))


class ContractTests(unittest.TestCase):
    def test_frontend_examples_validate(self):
        for name in ("battle", "village"):
            with self.subTest(name=name):
                fixture = example(name)
                request = TypeAdapter(RunRequest).validate_python(fixture["request"])
                accepted = RunCreated.model_validate(fixture["accepted"])
                run = RunView.model_validate(fixture["run"])
                page = EventsPage.model_validate(fixture["events"])
                self.assertEqual(run.kind, request.kind)
                self.assertEqual(run.run_id, accepted.run_id)
                self.assertTrue(all(event.run_id == run.run_id for event in page.events))
                self.assertEqual(page.next_after, page.events[-1].seq)

    def test_rejects_bad_coordinate_and_contradictory_validation(self):
        observation = example("battle")["run"]["result"]["observations"][0]
        observation["position"]["x"] = 1.01
        with self.assertRaises(ValidationError):
            BuildingObservation.model_validate(observation)

        validation = example("battle")["events"]["events"][2]["data"]
        with self.assertRaises(ValidationError):
            ValidationResult.model_validate(validation | {"passed": True})

    def test_validates_war_interval_and_simulator_action_shape(self):
        village = json.loads((EXAMPLES / "snapshots.json").read_text(encoding="utf-8"))[1]
        village["war_window"]["end"] = village["war_window"]["start"]
        with self.assertRaises(ValidationError):
            VillageState.model_validate(village)

        action = {
            "idempotency_key": "demo-key",
            "policy_id": "demo-policy",
            "trigger_event_id": "demo-event",
            "expected_version": 1,
            "kind": "use_ability",
        }
        with self.assertRaises(ValidationError):
            TypeAdapter(AgentAction).validate_python(action)
        parsed = TypeAdapter(AgentAction).validate_python(action | {"actor_id": "hero"})
        self.assertEqual(parsed.kind, "use_ability")


class FoundationTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.database = Path(directory) / "test.sqlite3"
        self.client = self.enterContext(TestClient(create_app(self.database)))
        self.store = SqliteStore(self.database)

    def create_run(self) -> str:
        request = TypeAdapter(RunRequest).validate_python(example("battle")["request"])
        return self.store.create_run(request, "demo-v1").run_id

    def test_api_serves_snapshots_and_reports_runner_status(self):
        self.assertEqual(self.client.get("/api/v1/health").json(), {"status": "ok"})
        profile = self.client.get("/api/v1/profiles/profile-01?version=1")
        self.assertEqual(profile.json()["source"], "fixture")
        self.assertEqual(self.client.get("/api/v1/villages/village-01").json()["war_status"], "scheduled")
        self.assertEqual(self.client.get("/api/v1/runs/missing/events").status_code, 404)
        self.assertEqual(self.client.post("/api/v1/runs", json={}).status_code, 422)
        gemini = example("battle")["request"] | {"mode": "gemini", "fixture_id": None}
        response = self.client.post("/api/v1/runs", json=gemini)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"]["code"], "IMAGE_REQUIRED")
        schema = self.client.get("/openapi.json").json()
        content = schema["paths"]["/api/v1/runs"]["post"]["requestBody"]["content"]
        self.assertIn("multipart/form-data", content)
        self.assertIn("BattleRunRequest", schema["components"]["schemas"])

    def test_lifecycle_requires_matching_validation_and_persists(self):
        run_id = self.create_run()
        self.store.start_run(run_id)
        battle = example("battle")
        result = RunView.model_validate(battle["run"]).result
        rejected = ValidationResult.model_validate(battle["events"]["events"][2]["data"])
        accepted = ValidationResult.model_validate(battle["events"]["events"][3]["data"])
        with self.assertRaises(RunStateError):
            self.store.finish_run(run_id, "approved", result=result, validation=rejected)
        with self.assertRaises(RunStateError):
            self.store.finish_run(
                run_id, "approved", result=result,
                validation=accepted.model_copy(update={"input_version": 2}),
            )
        self.assertEqual(self.client.get(f"/api/v1/runs/{run_id}").json()["status"], "running")
        self.assertEqual(self.store.get_events(run_id, 0, 50).next_after, 2)

        self.store.finish_run(run_id, "approved", result=result, validation=accepted)
        with TestClient(create_app(self.database)) as restarted:
            response = restarted.get(f"/api/v1/runs/{run_id}")
            self.assertEqual(response.json()["status"], "approved")
            page = restarted.get(f"/api/v1/runs/{run_id}/events?after=1&limit=2").json()
            self.assertEqual([event["kind"] for event in page["events"]], ["run_started", "run_finished"])
            self.assertEqual(page["next_after"], 3)

    def test_snapshot_versions_are_pinned_and_immutable(self):
        run_id = self.create_run()
        profile = self.store.get_profile("profile-01")
        with self.assertRaises(ValueError):
            self.store.save_snapshot(profile.model_copy(update={"troop_capacity": 20}))
        self.store.save_snapshot(profile.model_copy(update={"version": 2, "troop_capacity": 20}))
        with self.assertRaises(StaleSnapshot) as error:
            self.create_run()
        self.assertEqual(error.exception.current_version, 2)

        pinned = self.store.get_run(run_id).input
        self.assertEqual(self.store.get_profile(pinned.id, pinned.version).troop_capacity, 10)
        self.assertEqual(self.store.get_profile(pinned.id).troop_capacity, 20)

    def test_api_restart_finishes_interrupted_runs(self):
        queued = self.create_run()
        running = self.create_run()
        self.store.start_run(running)
        with TestClient(create_app(self.database)) as restarted:
            for run_id in (queued, running):
                path = f"/api/v1/runs/{run_id}"
                run = restarted.get(path).json()
                self.assertEqual(run["status"], "failed")
                self.assertEqual(run["error"]["code"], "RUN_INTERRUPTED")
                last = restarted.get(f"{path}/events").json()["events"][-1]
                self.assertEqual(last["kind"], "run_finished")

    def test_concurrent_events_have_distinct_ordered_sequences(self):
        run_id = self.create_run()
        self.store.start_run(run_id)
        details = EventDetails(stage="critic", kind="tool_completed", data={"tool": "test-tool"})
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(self.store.append_event, [run_id] * 12, [details] * 12))
        page = self.store.get_events(run_id, 2, 100)
        self.assertEqual([event.seq for event in page.events], list(range(3, 15)))
        self.assertEqual(page.next_after, 14)
