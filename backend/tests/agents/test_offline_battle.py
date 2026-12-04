import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.contracts.runs import ValidationIssue, ValidationResult
from backend.app.db import SqliteStore
from backend.app.main import create_app

EXAMPLE = Path(__file__).resolve().parents[3] / "contracts" / "examples" / "battle.json"


class OfflineBattleTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        database = Path(directory) / "test.sqlite3"
        self.client = self.enterContext(TestClient(create_app(database)))
        self.store = SqliteStore(database)
        self.request = json.loads(EXAMPLE.read_text(encoding="utf-8"))["request"]

    def run_battle(self) -> tuple[dict, str]:
        response = self.client.post("/api/v1/runs", json=self.request)
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()["status"], "queued")
        path = f"/api/v1/runs/{response.json()['run_id']}"
        result = self.client.get(path)
        self.assertEqual(result.status_code, 200)
        return result.json(), path

    def test_approves_corrected_proposal_and_paginates_actual_events(self):
        result, path = self.run_battle()
        self.assertEqual(result["status"], "approved")
        self.assertEqual(result["result"]["plan"]["army"], {"demo-troop": 10})
        self.assertEqual(result["result"]["observations"][0]["source"], "fixture")

        events = []
        cursor = 0
        for _ in range(12):
            page = self.client.get(f"{path}/events", params={"limit": 2, "after": cursor}).json()
            if not page["events"]:
                self.assertEqual(page["next_after"], cursor)
                break
            events.extend(page["events"])
            cursor = page["next_after"]
        else:
            self.fail("Event pagination did not stop")
        self.assertEqual([event["seq"] for event in events], list(range(1, len(events) + 1)))
        self.assertEqual(events[0]["kind"], "run_queued")
        self.assertEqual(events[-1]["kind"], "run_finished")
        plans = [event["data"]["plan"]["army"] for event in events if event["kind"] == "proposal_created"]
        self.assertEqual(plans, [{"demo-troop": 11}, {"demo-troop": 10}])
        checks = [event for event in events if event["kind"] == "validation_completed"]
        self.assertEqual([event["attempt"] for event in checks], [1, 2])
        self.assertFalse(checks[0]["data"]["passed"])
        self.assertEqual(checks[0]["data"]["issues"][0]["code"], "ARMY_CAPACITY_EXCEEDED")
        self.assertGreaterEqual(checks[0]["duration_ms"], 0)
        self.assertTrue(checks[1]["data"]["passed"])
        self.assertEqual(checks[1]["data"]["proposal_id"], result["result"]["proposal_id"])
        self.assertIn("revision_requested", [event["kind"] for event in events])
        review, finish = events[-2:]
        self.assertEqual(review["stage"], "reviewer")
        self.assertTrue(review["data"]["passed"])
        self.assertEqual(finish["data"]["status"], "approved")

    def test_conflict_returns_current_version_and_revision_uses_it(self):
        profile = self.store.get_profile("profile-01")
        self.store.save_snapshot(profile.model_copy(update={"version": 2, "troop_capacity": 4}))
        stale = self.client.post("/api/v1/runs", json=self.request)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["detail"]["current_version"], 2)

        self.request["profile"]["version"] = 2
        result, _ = self.run_battle()
        self.assertEqual(result["status"], "approved")
        self.assertEqual(result["input"]["version"], 2)
        self.assertEqual(result["result"]["plan"]["army"], {"demo-troop": 4})

    def test_dashboard_retains_panel_state_when_activity_is_drained(self):
        result, path = self.run_battle()
        first = self.client.get(f"{path}/dashboard", params={"limit": 2}).json()
        self.assertEqual(first["run"], result)
        self.assertEqual(first["activity"]["next_after"], 2)
        panels = {(event["stage"], event["kind"]): event for event in first["panel_events"]}
        self.assertTrue(panels["critic", "validation_completed"]["data"]["passed"])
        self.assertTrue(panels["reviewer", "tool_completed"]["data"]["passed"])
        self.assertEqual(panels["scout", "observations_recorded"]["data"]["source"], "fixture")
        last_seq = first["panel_events"][-1]["seq"]
        drained = self.client.get(f"{path}/dashboard", params={"after": last_seq}).json()
        self.assertEqual(drained["panel_events"], first["panel_events"])
        self.assertEqual(drained["activity"], {"events": [], "next_after": last_seq})

    def test_unknown_fixture_and_profile_are_rejected(self):
        bad_fixture = self.request | {"fixture_id": "missing"}
        bad_profile = self.request | {"profile": {"id": "missing", "version": 1}}
        for request in (bad_fixture, bad_profile):
            with self.subTest(request=request):
                reply = self.client.post("/api/v1/runs", json=request)
                self.assertEqual(reply.status_code, 404)

    def test_no_legal_revision_ends_in_rejection(self):
        profile = self.store.get_profile("profile-01")
        self.store.save_snapshot(profile.model_copy(update={"version": 2, "troop_capacity": 0}))
        self.request["profile"]["version"] = 2
        result, path = self.run_battle()
        self.assertEqual(result["status"], "rejected")
        self.assertIsNone(result["result"])
        events = self.client.get(f"{path}/events").json()["events"]
        self.assertFalse(any(event["stage"] == "reviewer" for event in events))

    def test_persistent_rejection_stops_at_three_proposals(self):
        def reject(proposal, profile, observations, catalog):
            return ValidationResult(
                proposal_id=proposal.id, input_version=profile.version, passed=False,
                issues=[ValidationIssue(
                    code="ARMY_CAPACITY_EXCEEDED", severity="error", path="/army", message="Test rejection",
                )],
            )

        with patch("backend.app.agents.battle.validate_fixture_attack", side_effect=reject) as validator:
            result, _ = self.run_battle()
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(validator.call_count, 3)

    def test_unexpected_tool_error_finishes_the_run(self):
        with (
            patch("backend.app.agents.battle.validate_fixture_attack", side_effect=RuntimeError("test failure")),
            self.assertLogs("backend.app.agents.battle", level="ERROR"),
        ):
            result, path = self.run_battle()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["code"], "BATTLE_RUN_FAILED")
        self.assertEqual(self.client.get(f"{path}/events").json()["events"][-1]["kind"], "run_finished")
