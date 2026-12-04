from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient

from backend.app.db import SqliteStore
from backend.app.game.recovery import checkpoints, observe_hud, recover_simulation
from backend.app.main import create_app


class RecoveryTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "recovery.sqlite3"
        self.app = create_app(self.path)
        self.client = self.enterContext(TestClient(self.app))

    def scenario(self, name):
        result = self.client.post("/api/v1/simulations", params={"scenario": name})
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def step(self, view, **changes):
        state = view["state"]
        result = self.client.post(f"/api/v1/simulations/{state['id']}/step",
                                  json={"expected_version": state["version"], **changes})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_critical_hero_recovery_uses_the_verified_policy(self):
        current = self.scenario("low-hero-health")
        current = self.step(current)
        item = current["recovery"]["timeline"][0]
        self.assertEqual(item["kind"], "critical_hero_health")
        self.assertEqual(item["validation"], "Reaction policy passed")
        self.assertTrue(current["actions"])
        self.assertFalse(current["state"]["actors"]["demo-hero"]["ability_available"])
        later = self.step(current)
        self.assertEqual(len(later["recovery"]["timeline"]), 1)

    def test_early_spell_expenditure_revises_only_remaining_strategy(self):
        current = self.step(self.scenario("sustained-pressure"), cast_spell=True)
        recovery = current["recovery"]
        self.assertEqual(recovery["original"]["spells"], {"demo-spell": 1})
        self.assertEqual(recovery["active_plan"]["spells"], {})
        self.assertEqual(recovery["timeline"][0]["validation"], "Critic passed")
        self.assertEqual(self.step(current)["recovery"]["revisions"], 1)

    def test_memory_persists_feedback_patterns_and_profile_isolation(self):
        for _ in range(2):
            battle = self.step(self.scenario("sustained-pressure"), cast_spell=True)
        battle_id = battle["state"]["id"]
        base = "/api/v1/battle-memory/profile-01"
        saved = self.client.put(f"{base}/{battle_id}/feedback", json={"note": "Hold until engagement."})
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(self.client.put(f"/api/v1/battle-memory/other/{battle_id}/feedback", json={"note": "No"}).status_code, 404)
        self.assertEqual(self.client.get(base).json()["patterns"]["simulation"][0]["battles"], 2)
        self.assertEqual(self.client.post(base + "/replays", json={"outcome": "Victory", "synthetic": True}).status_code, 201)
        reopened = SqliteStore(self.path)
        reopened.initialize()
        self.assertEqual(reopened.battle_experience("profile-01", battle_id).feedback, "Hold until engagement.")
        self.assertEqual(reopened.battle_history("profile-01", "replay")[0].outcome, "Victory")
        self.assertIn("early_spell_expenditure", {item["kind"] for item in reopened.planning_history("profile-01", "simulation")})
        self.assertEqual(reopened.planning_history("profile-01", "live"), [])
        self.assertEqual(reopened.planning_history("other", "simulation"), [])

    def test_critic_rejection_does_not_replace_plan_and_bounds_revisions(self):
        current = self.step(self.scenario("sustained-pressure"), auto_decide=False, cast_spell=True)
        sim = self.app.state.simulations.get(current["state"]["id"])
        initial = checkpoints(sim.recovery.original, simulation=True)
        critic = Mock(return_value=SimpleNamespace(passed=False, issues=[SimpleNamespace(code="INVALID")]))
        rejected = recover_simulation(initial, sim.state, sim.events, None, critic, False)
        self.assertEqual(rejected.active_plan, initial.original)
        self.assertIn("Critic rejected", rejected.timeline[0].validation)
        self.assertIsNone(rejected.timeline[0].recommendation)
        initial.revisions = 2
        critic.reset_mock()
        recovery = recover_simulation(initial, sim.state, sim.events, None, critic, False)
        critic.assert_not_called()
        self.assertIsNone(recovery.timeline[0].recommendation)

    def test_unknown_hud_and_stale_events_do_not_create_failures(self):
        view = checkpoints(None)
        self.assertFalse(observe_hud(view, "UNKNOWN_SCREEN"))
        self.assertTrue(observe_hud(view, "BATTLE_ACTIVE"))
        current = self.scenario("sustained-pressure")
        advanced = self.step(current, cast_spell=True)
        sim = self.app.state.simulations.get(current["state"]["id"])
        clean_view = checkpoints(sim.recovery.original, simulation=True)
        stale = [item.model_copy(update={"state_version": item.state_version - 1}) for item in sim.events]
        checked = recover_simulation(clean_view, sim.state, stale, None, None, False)
        self.assertFalse(checked.timeline)
        self.assertEqual(advanced["recovery"]["revisions"], 1)
