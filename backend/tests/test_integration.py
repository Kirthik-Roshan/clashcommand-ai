import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.main import create_app


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.database = self.folder / "clash.sqlite3"
        self.enterContext(patch.dict(os.environ, {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": "", "GEMINI_MODEL": ""}))
        self.client = self.enterContext(TestClient(create_app(self.database)))

    def test_configuration_and_recent_runs(self):
        self.assertEqual(self.client.get("/api/v1/config").json(), {"gemini_configured": False})
        self.assertEqual(self.client.get("/api/v1/runs").json(), [])
        profile = self.client.post("/api/v1/demo/profiles", json={
            "troop_capacity": 6, "spell_capacity": 0, "troop_unlocked": True,
        }).json()
        accepted = self.client.post("/api/v1/runs", json={
            "kind": "battle", "mode": "fixture", "fixture_id": "battle-01",
            "profile": {"id": profile["id"], "version": profile["version"]},
        }).json()
        run = self.client.get("/api/v1/runs?limit=1").json()[0]
        self.assertEqual((run["run_id"], run["status"]), (accepted["run_id"], "approved"))
        self.assertEqual(run["result"]["plan"]["army"], {"demo-troop": 6})
        self.assertEqual(self.client.get("/api/v1/profiles/profile-01").json()["troop_capacity"], 10)
        with TestClient(create_app(self.database)) as restarted:
            self.assertEqual(restarted.get("/api/v1/runs").json()[0], run)

    def test_invalid_village_inputs_are_not_saved(self):
        valid = {
            "gold": 300, "elixir": 150, "builder_count": 1, "lab_ready": True,
            "candidate_ids": ["demo-hero-02"], "war_status": "none",
        }
        for invalid in ({"candidate_ids": ["missing"]}, {"war_status": "scheduled"}, {"builder_count": -1}):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.client.post("/api/v1/demo/villages", json=valid | invalid).status_code, 422)
        village = self.client.post("/api/v1/demo/villages", json=valid)
        self.assertEqual(village.status_code, 201)
        view = village.json()
        self.assertEqual(view["balances"]["gold"], 300)
        self.assertEqual(self.client.get("/api/v1/villages/village-01").json()["balances"]["gold"], 100)

    def test_simulation_manual_mode_and_single_use_spell(self):
        session = self.client.post("/api/v1/simulations?scenario=sustained-pressure").json()
        url = "/api/v1/simulations/" + session["state"]["id"]
        first = self.client.post(url + "/step", json={
            "expected_version": 1, "auto_decide": False, "inject_damage": True, "cast_spell": True,
        }).json()
        self.assertEqual({event["kind"] for event in first["events"]},
                         {"timer_changed", "hero_hp_low", "trap_triggered", "spell_cast"})
        self.assertEqual(first["actions"], [])
        self.assertIsNone(first["decision_ms"])
        self.assertEqual(first["state"]["inventory"]["demo-spell"], 0)
        self.assertEqual(next(unit["hp"] for unit in first["field"] if unit["role"] == "defense"), 35)
        spent = self.client.post(url + "/step", json={
            "expected_version": first["state"]["version"], "cast_spell": True,
        })
        self.assertEqual(spent.status_code, 409)
        self.assertEqual(self.client.get(url).json(), first)
        second = self.client.post(url + "/step", json={"expected_version": first["state"]["version"]}).json()
        self.assertEqual(second["actions"][0]["kind"], "use_ability")
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_production_is_served_from_same_origin(self):
        frontend = self.folder / "dist"
        (frontend / "assets").mkdir(parents=True)
        (frontend / "index.html").write_text('<script type="module" src="/assets/app.js"></script>')
        (frontend / "assets" / "app.js").write_text('export {};')
        with patch("backend.app.main.FRONTEND", frontend):
            client = TestClient(create_app(self.database))
            page = client.get("/")
            self.assertEqual(page.status_code, 200)
            self.assertIn("/assets/app.js", page.text)
            self.assertEqual(client.get("/assets/app.js").text, "export {};")
