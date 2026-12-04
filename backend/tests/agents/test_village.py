import json
import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from backend.app.game.catalog import load_fixture_upgrade_catalog
from backend.app.game.upgrades import schedule_upgrades, validate_schedule
from backend.app.contracts.game import TimeWindow, VillageState
from backend.app.contracts.runs import VillageProposal
from backend.app.db import SqliteStore
from backend.app.main import create_app

EXAMPLE = Path(__file__).resolve().parents[3] / "contracts" / "examples" / "village.json"


class VillageWorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        database = Path(directory) / "test.sqlite3"
        self.client = self.enterContext(TestClient(create_app(database)))
        self.store = SqliteStore(database)
        self.example = json.loads(EXAMPLE.read_text(encoding="utf-8"))

    def run_village(self, version: int = 1) -> tuple[dict, list[dict]]:
        request = self.example["request"] | {"village": {"id": "village-01", "version": version}}
        accepted = self.client.post("/api/v1/runs", json=request)
        self.assertEqual(accepted.status_code, 202)
        path = f"/api/v1/runs/{accepted.json()['run_id']}"
        return self.client.get(path).json(), self.client.get(f"{path}/events").json()["events"]

    def test_reviewer_catches_war_conflict_and_approves_revision(self):
        run, events = self.run_village()
        self.assertEqual(run["status"], "approved")
        self.assertEqual(run["result"]["plan"], self.example["run"]["result"]["plan"])
        checks = [event for event in events if event["kind"] == "validation_completed"]
        self.assertEqual([event["data"]["passed"] for event in checks], [False, True])
        self.assertEqual(checks[0]["data"]["issues"][0]["code"], "WAR_HERO_UNAVAILABLE")
        self.assertEqual(checks[1]["data"]["proposal_id"], run["result"]["proposal_id"])

    def test_hero_upgrade_may_end_exactly_at_war_start(self):
        state = self.store.get_village("village-01")
        war = TimeWindow(start=state.as_of + timedelta(hours=4), end=state.as_of + timedelta(hours=8))
        self.store.save_snapshot(state.model_copy(update={"version": 2, "war_window": war}))
        run, events = self.run_village(2)
        self.assertEqual(run["status"], "approved")
        plan = run["result"]["plan"]
        self.assertIn("demo-hero-02", [item["upgrade_id"] for item in plan["scheduled"]])
        self.assertIn({"upgrade_id": "demo-building-02", "reason_code": "INSUFFICIENT_RESOURCES"}, plan["deferred"])
        self.assertFalse(any(event["kind"] == "revision_requested" for event in events))

    def test_unknown_war_window_requests_input(self):
        state = self.store.get_village("village-01")
        self.store.save_snapshot(VillageState.model_validate(state.model_dump() | {
            "version": 2, "war_status": "unknown", "war_window": None,
        }))
        run, _ = self.run_village(2)
        self.assertEqual(run["status"], "needs_input")
        self.assertEqual(run["error"]["code"], "UNKNOWN_WAR_WINDOW")

    def test_independent_checker_rejects_occupied_slot_and_wrong_cost(self):
        state = self.store.get_village("village-01")
        catalog = load_fixture_upgrade_catalog()
        plan = schedule_upgrades(state, ["demo-building-02"], catalog)
        plan.scheduled[0] = plan.scheduled[0].model_copy(update={"slot_id": "builder-2", "cost": {"gold": 0}})
        proposal = VillageProposal(
            id="candidate", run_id="test", attempt=1, input_version=1, created_at=state.as_of,
            kind="village", plan=plan,
        )
        outcome = validate_schedule(proposal, state, catalog)
        self.assertFalse(outcome.passed)
        self.assertEqual({issue.code for issue in outcome.issues}, {"SLOT_UNAVAILABLE", "CATALOG_MISMATCH"})
