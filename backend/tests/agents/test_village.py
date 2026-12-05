import json
import unittest
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from backend.app.agents.gemini import GeminiScout
from backend.app.game.catalog import load_fixture_upgrade_catalog
from backend.app.game.upgrades import schedule_upgrades, validate_schedule
from backend.app.contracts.game import TimeWindow, VillageState
from backend.app.contracts.runs import VillageProposal
from backend.app.db import SqliteStore
from backend.app.main import create_app
from backend.app.village_planning import VillagePlanningInput, cwl_windows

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

    def test_screenshot_upload_uses_gemini_and_keeps_unreadable_values_unknown(self):
        synthetic = BytesIO()
        Image.new("RGB", (10, 10)).save(synthetic, "PNG")
        app = self.client.app
        app.state.scout = GeminiScout("test", "test-model", app.state.resources)
        with patch("backend.app.agents.gemini.genai.Client") as connect:
            generate = connect.return_value.__enter__.return_value.models.generate_content
            generate.return_value = SimpleNamespace(text=json.dumps({
                "home_village": True, "town_hall": 13, "balances": {"gold": 2000000},
                "suggestions": [{"name": "Army Camp", "kind": "building", "reason": "Check for more army space."}],
            }))
            response = self.client.post("/api/v1/villages/analyze", content=synthetic.getvalue(),
                                        headers={"Content-Type": "image/png"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["balances"], {"gold": 2000000})
            self.assertIsNone(response.json()["free_builders"])
            self.assertEqual(response.json()["suggestions"][0]["name"], "Army Camp")
            bad = self.client.post("/api/v1/villages/analyze", content=b"not an image",
                                   headers={"Content-Type": "image/png"})
            self.assertEqual(bad.status_code, 422)
            generate.assert_called_once()
            self.assertEqual(self.client.get("/api/v1/runs").json(), [])

    def test_confirmed_plan_reschedules_heroes_around_cwl_without_blocking_buildings(self):
        now = datetime(2027, 1, 3, tzinfo=timezone.utc)
        settings = {
            "balances": {"gold": 150, "dark-elixir": 100}, "free_builders": 1, "lab_ready": True, "cwl": True,
            "upgrades": [
                {"name": "Archer Queen", "kind": "hero", "level": 50, "resource": "dark-elixir", "cost": 100, "duration_minutes": 180},
                {"name": "Cannon", "kind": "building", "level": 8, "resource": "gold", "cost": 100, "duration_minutes": 60},
                {"name": "Dragon", "kind": "research", "level": 5, "resource": "elixir", "cost": 90, "duration_minutes": 60},
            ],
        }
        with patch("backend.app.main.datetime") as clock:
            clock.now.return_value = now
            accepted = self.client.post("/api/v1/villages/plans", json=settings)
            self.assertEqual(accepted.status_code, 202, accepted.text)
            immediate = self.client.post("/api/v1/villages/plans", json=settings | {"cwl": False})
            self.assertEqual(immediate.status_code, 202, immediate.text)
        path = f"/api/v1/runs/{accepted.json()['run_id']}"
        approved = self.client.get(path).json()
        self.assertEqual(approved["status"], "approved", approved)
        plan = approved["result"]["plan"]
        by_id = {item["upgrade_id"]: item for item in plan["scheduled"]}
        self.assertEqual(by_id["upgrade-1"]["start"], "2027-01-11T00:00:00Z")
        self.assertEqual(by_id["upgrade-2"]["start"], "2027-01-03T00:00:00Z")
        self.assertEqual(plan["deferred"], [{"upgrade_id": "upgrade-3", "reason_code": "RESOURCE_BALANCE_UNKNOWN"}])
        self.assertNotIn("Archer Queen", self.client.get(f"{path}/events").text)
        run = self.client.get(f"/api/v1/runs/{immediate.json()['run_id']}").json()
        self.assertEqual(run["result"]["plan"]["scheduled"][0]["start"], "2027-01-03T00:00:00Z")
        self.assertEqual([window.start.month for window in cwl_windows(now)], [1, 2])

        state, catalog = VillagePlanningInput.model_validate(settings).snapshot(now)
        invalid = schedule_upgrades(state.model_copy(update={"cwl_windows": []}), state.candidate_ids, catalog)
        proposal = VillageProposal(id="candidate", run_id="test", attempt=1, input_version=1, created_at=now,
                                   kind="village", plan=invalid)
        self.assertEqual([issue.code for issue in validate_schedule(proposal, state, catalog).issues],
                         ["CWL_HERO_UNAVAILABLE"])
