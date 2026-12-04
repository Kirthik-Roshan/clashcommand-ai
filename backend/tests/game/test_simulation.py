import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from backend.app.main import create_app


class SimulationTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.client = self.enterContext(TestClient(create_app(Path(directory) / "test.sqlite3")))
        created = self.client.post("/api/v1/simulations")
        self.assertEqual(created.status_code, 201)
        self.initial = created.json()
        self.url = f"/api/v1/simulations/{self.initial['state']['id']}"

    def test_seeded_hero_event_applies_ability_exactly_once(self):
        self.assertEqual(self.initial["state"]["actors"]["demo-hero"]["hp"], 80)
        step = self.client.post(f"{self.url}/step", json={"expected_version": 1})
        self.assertEqual(step.status_code, 200)
        current = step.json()
        events = current["events"]
        self.assertEqual([event["kind"] for event in events], ["timer_changed", "hero_hp_low"])
        self.assertEqual(events[1]["value"], 60)
        self.assertTrue(all(event["source"] == "simulation" for event in events))
        self.assertGreaterEqual(current["decision_ms"], 0)
        [applied] = current["actions"]
        self.assertEqual(applied["kind"], "use_ability")
        self.assertEqual(applied["expected_version"], events[1]["state_version"])
        self.assertEqual(applied["trigger_event_id"], events[1]["id"])
        self.assertEqual(current["state"]["actors"]["demo-hero"], {"hp": 80, "ability_available": False})

        retry = self.client.post(f"{self.url}/step", json={"expected_version": 1})
        self.assertEqual(retry.status_code, 409)
        self.assertEqual(retry.json()["detail"]["current_version"], current["state"]["version"])
        self.assertEqual(self.client.get(self.url).json(), current)

        later = self.client.post(f"{self.url}/step", json={"expected_version": current["state"]["version"]}).json()
        self.assertEqual(later["actions"], [])
        self.assertFalse(later["state"]["actors"]["demo-hero"]["ability_available"])

    def test_finished_simulation_does_not_advance_again(self):
        current = self.initial
        for _ in range(6):
            current = self.client.post(f"{self.url}/step", json={
                "expected_version": current["state"]["version"],
            }).json()
            if current["finished"]:
                break
        self.assertTrue(current["finished"])
        response = self.client.post(f"{self.url}/step", json={"expected_version": current["state"]["version"]})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "SIMULATION_FINISHED")
        self.assertEqual(self.client.get("/api/v1/simulations/missing").status_code, 404)
