import json
import os
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from google.genai.errors import APIError
from httpx import ReadTimeout
from PIL import Image

from backend.app.main import create_app

METADATA = {"kind": "battle", "mode": "gemini", "profile": {"id": "profile-01", "version": 1}}


class GeminiWorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.database = Path(directory) / "test.sqlite3"
        self.enterContext(patch.dict(os.environ, {"GEMINI_API_KEY": "test-key", "GEMINI_MODEL": "test-scout"}))
        self.client = self.enterContext(TestClient(create_app(self.database)))
        constructor = self.enterContext(patch("backend.app.agents.gemini.genai.Client"))
        self.provider = constructor.return_value.__enter__.return_value.models.generate_content
        with BytesIO() as file:
            Image.new("RGB", (4, 4)).save(file, format="PNG")
            self.screenshot = file.getvalue()

    def upload(self, contents: bytes | None = None, *, filename: str = "demo.png", media_type: str = "image/png"):
        return self.client.post("/api/v1/runs", data={"request": json.dumps(METADATA)},
                                files={"image": (filename, self.screenshot if contents is None else contents, media_type)})

    def read_run(self, response) -> tuple[dict, list[dict]]:
        self.assertEqual(response.status_code, 202, response.text)
        path = f"/api/v1/runs/{response.json()['run_id']}"
        return self.client.get(path).json(), self.client.get(f"{path}/events").json()["events"]

    def test_upload_returns_validated_scout_observations_and_demo_plan(self):
        self.provider.return_value = SimpleNamespace(text=json.dumps({"observations": [
            {"building_id": "cannon", "position": {"x": 0.73, "y": 0.4}, "confidence": 0.9},
            {"building_id": "archer-tower", "position": {"x": 0.22, "y": 0.3}, "confidence": 0.2},
        ]}))
        run, events = self.read_run(self.upload())
        self.assertEqual(run["status"], "approved")
        self.assertEqual(run["mode"], "gemini")
        first, second = run["result"]["observations"]
        self.assertEqual((first["source"], first["building_id"]), ("model", "cannon"))
        self.assertIsNone(second["building_id"])
        self.assertEqual(run["result"]["plan"]["callouts"][0]["evidence_ids"], [first["id"]])
        self.assertEqual(run["result"]["plan"]["army"], {"demo-troop": 10})
        self.assertEqual(self.provider.call_count, 1)
        kwargs = self.provider.call_args.kwargs
        self.assertEqual(kwargs["contents"][1].inline_data.mime_type, "image/png")
        self.assertEqual(kwargs["config"].response_mime_type, "application/json")
        self.assertTrue(any(event["kind"] == "observations_recorded" and event["stage"] == "scout" for event in events))

    def test_model_strategy_revises_after_a_deterministic_rejection(self):
        training = self.client.post('/api/v1/simulations').json()
        step = self.client.post(f"/api/v1/simulations/{training['state']['id']}/step",
                                json={"expected_version": 1, "cast_spell": True})
        self.assertEqual(step.status_code, 200)
        scout = {"observations": [{"building_id": "cannon", "position": {"x": .8, "y": .6}, "confidence": .9}]}
        maneuver = {
            "troops": 11, "spells": 0, "use_hero": True, "entry": {"x": .2, "y": .9},
            "deployment": {"x": .3, "y": .7}, "threats": ["vision-1"],
        }
        self.provider.side_effect = [
            SimpleNamespace(text=json.dumps(payload)) for payload in (scout, maneuver, maneuver | {"troops": 10})
        ]
        with patch.dict(METADATA, {"strategy": "gemini"}):
            run, events = self.read_run(self.upload())
        self.assertEqual(run["status"], "approved")
        self.assertEqual(run["result"]["plan"]["army"], {"demo-troop": 10})
        self.assertGreater(run["result"]["alternate_entry"]["x"], .5)
        self.assertEqual(run["result"]["contingency"]["actor_id"], "demo-hero")
        simulation = self.client.post("/api/v1/simulations", params={"policy_run_id": run["run_id"]}).json()
        self.assertEqual(simulation["policy"], run["result"]["contingency"])
        observed = self.client.post(f"/api/v1/simulations/{simulation['state']['id']}/step",
                                    json={"expected_version": 1}).json()
        self.assertEqual(observed["decision"]["outcome"], "applied")
        critic = [event for event in events if event["kind"] == "validation_completed"]
        self.assertEqual([event["data"]["passed"] for event in critic], [False, True])
        self.assertEqual(self.provider.call_count, 3)
        feedback = json.loads(self.provider.call_args.kwargs["contents"][1])
        self.assertEqual(feedback["validation_issues"][0]["code"], "ARMY_CAPACITY_EXCEEDED")
        first_plan = json.loads(self.provider.call_args_list[1].kwargs["contents"][1])
        self.assertIn("early_spell_expenditure", {item["kind"] for item in first_plan["historical_patterns_for_planning_only"]})

    def test_scout_retries_truncated_json_and_retains_valid_observations(self):
        self.provider.side_effect = [
            SimpleNamespace(text='{"observations":[{"building_id":'),
            SimpleNamespace(text='```json\n{"observations":[{"building_id":"Town Hall","position":{"x":0.7,"y":0.5},'
                                 '"confidence":0.95,"town_hall_level":"TH 13"},'
                                 '{"building_id":"unknown","position":{"x":17,"y":0.3},"confidence":0.8}]}\n```'),
        ]
        run, _ = self.read_run(self.upload())
        self.assertEqual(run["status"], "approved")
        self.assertEqual(self.provider.call_count, 2)
        observation, = run["result"]["observations"]
        self.assertEqual((observation["building_id"], observation["town_hall_level"]), ("town-hall", 13))

    def test_scout_json_mode_records_rest_usage_without_live_coaching(self):
        self.provider.return_value = SimpleNamespace(
            text='{"observations":[]}', usage_metadata=SimpleNamespace(prompt_token_count=50, candidates_token_count=8,
                                                                      total_token_count=58),
        )
        run, _ = self.read_run(self.upload())
        self.assertEqual(run["status"], "needs_input")
        config = self.provider.call_args.kwargs["config"]
        self.assertEqual(config.response_mime_type, "application/json")
        self.assertIn("observations", config.response_json_schema["properties"])
        usage = self.client.get("/api/v1/resource-usage").json()["rest"]["test-scout"]
        self.assertEqual((usage["requests"], usage["turns"], usage["actual"]["total"]), (1, 1, 58))

    def test_empty_observations_need_a_clearer_image(self):
        self.provider.return_value = SimpleNamespace(text='{"observations": []}')
        run, _ = self.read_run(self.upload())
        self.assertEqual(run["status"], "needs_input")
        self.assertEqual(run["error"]["code"], "INSUFFICIENT_OBSERVATIONS")

    def test_provider_errors_and_invalid_output_have_safe_terminal_codes(self):
        for failure, code in (
            (ReadTimeout("private details"), "MODEL_TIMEOUT"),
            (APIError(429, {"error": {"message": "private details"}}), "MODEL_RATE_LIMITED"),
            (None, "INVALID_MODEL_OUTPUT"),
        ):
            with self.subTest(code=code):
                from backend.app.ai_resources import ResourceManager
                self.client.app.state.scout.resources = ResourceManager()
                self.provider.side_effect = failure
                self.provider.return_value = SimpleNamespace(text="private details")
                run, events = self.read_run(self.upload())
                self.assertEqual(run["status"], "failed")
                self.assertEqual(run["error"]["code"], code)
                self.assertEqual(events[-1]["data"]["code"], code)
                self.assertNotIn("private details", json.dumps([run, events]))

    def test_invalid_and_oversized_images_never_reach_provider(self):
        self.assertEqual(self.upload(b"corrupt").json()["detail"]["code"], "INVALID_IMAGE")
        self.assertEqual(self.upload(media_type="image/gif").status_code, 415)
        with patch("backend.app.submission.MAX_IMAGE_BYTES", 10):
            self.assertEqual(self.upload().status_code, 413)
        self.provider.assert_not_called()

    def test_upload_requires_provider_configuration(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""}):
            with TemporaryDirectory() as directory:
                with TestClient(create_app(Path(directory) / "test.sqlite3")) as unconfigured:
                    result = unconfigured.post("/api/v1/runs", data={"request": json.dumps(METADATA)},
                                               files={"image": ("demo.png", self.screenshot, "image/png")})
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.json()["detail"]["code"], "GEMINI_NOT_CONFIGURED")
        self.provider.assert_not_called()
