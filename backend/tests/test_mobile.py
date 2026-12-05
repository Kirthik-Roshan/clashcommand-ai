import asyncio
import json
from contextlib import closing
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

import av
import cv2
from fastapi.testclient import TestClient
import numpy as np

from backend.app.main import create_app
from backend.app.ai_resources import Budget, ResourceDenied
from backend.app.live_metrics import LiveMetrics
from backend.app.mobile_live import LiveCoach
from backend.app.mobile_capture import (
    AndroidMirror, CaptureError, CaptureSettings, FrameBuffer, MirrorSession, classify_hud, find_android_tools, h264_images,
)

RECORDING = Path(__file__).resolve().parents[2] / "frontend" / "tests" / "fixtures" / "recorded-frame-change.mp4"


def artificial_frame() -> np.ndarray:
    """Synthetic screen image with enough edges to exercise measured frame quality."""
    image = np.full((450, 800, 3), (65, 80, 70), dtype=np.uint8)
    for x in range(0, 800, 30):
        for y in range(0, 450, 30):
            if (x + y) % 60 == 0:
                cv2.rectangle(image, (x, y), (x + 14, y + 14), (235, 209, 185), -1)
    return image


class FrameSelectionTests(TestCase):
    def test_stability_confirmation_duplicate_and_reanalysis(self):
        frames = FrameBuffer(CaptureSettings())
        image = artificial_frame()
        frames.label("SCOUTING")
        self.assertEqual(frames.status(True, 0)["screen"], "UNKNOWN_SCREEN")
        frames.label("SCOUTING")
        frames.publish(image, 0)
        frames.publish(np.roll(image, 13, axis=1), .5)
        self.assertEqual(frames.status(True, .5)["phase"], "WAITING_FOR_STABLE_FRAME")
        frames.publish(image, 1)
        frames.publish(image, 2.6)
        self.assertEqual(frames.status(True, 2.6)["phase"], "WAITING_FOR_FULL_BASE")
        with self.assertRaisesRegex(CaptureError, "whole base"):
            frames.capture(4, False, True, False, now=2.6)
        frame = frames.capture(4, True, True, False, now=2.6)
        frames.mark_captured(frame)
        with self.assertRaisesRegex(CaptureError, "already captured"):
            frames.capture(4, True, True, False, now=2.6)
        self.assertIs(frames.capture(4, True, True, True, now=2.6), frame)
        with self.assertRaisesRegex(CaptureError, "No current"):
            frames.capture(4, True, True, True, now=40)

    def test_automatic_snapshot_waits_for_scout_stability_and_retains_the_exact_frame(self):
        frames = FrameBuffer(CaptureSettings())
        image = artificial_frame()
        at = monotonic()
        frames.publish(image, at, automatic=True)
        frames.publish(image, at + 1.4, automatic=True)
        self.assertIsNone(frames.status(True, at + 1.4)["auto_snapshot"])
        frames.label("SCOUTING")
        frames.label("SCOUTING")
        frames.publish(np.roll(image, 13, axis=1), at + 1.6, automatic=True)
        self.assertIsNone(frames.status(True, at + 1.6)["auto_snapshot"])
        stable = frames.publish(np.roll(image, 13, axis=1), at + 3, automatic=True)
        self.assertIs(frames.automatic_image(stable.sequence), stable)
        self.assertEqual(frames.status(True, at + 3)["phase"], "BASE_CAPTURED")
        frames.publish(stable.image, at + 12.5, automatic=True)
        frames.publish(stable.image, at + 14, automatic=True)
        self.assertEqual(frames.status(True, at + 14)["auto_snapshot"], stable.sequence)

    def test_manual_scout_arm_ignores_portrait_and_expires(self):
        frames = FrameBuffer(CaptureSettings())
        portrait = cv2.rotate(artificial_frame(), cv2.ROTATE_90_CLOCKWISE)
        frames.set_manual_scout(True)
        at = monotonic()
        frames.publish(portrait, at, automatic=True)
        frames.publish(portrait, at + 1.4, automatic=True)
        self.assertIsNone(frames.status(True, at + 1.4)["auto_snapshot"])
        frames.publish(artificial_frame(), at + 30, automatic=True)
        frames.publish(artificial_frame(), at + 31.4, automatic=True)
        self.assertIsNone(frames.status(True, at + 31.4)["auto_snapshot"])

    def test_hud_rules_require_recognizable_controls(self):
        for text, expected in (
            ("Return to War Map", "SCOUTING"), ("End Scout", "SCOUTING"),
            ("Total Damage 56% Return Home", "BATTLE_COMPLETE"), ("End Battle", "BATTLE_ACTIVE"),
            ("War Details / Battle Day", "WAR_MAP"), ("Attack / Shop", "HOME_VILLAGE"),
            ("Attack", "UNKNOWN_SCREEN"), ("notification text", "UNKNOWN_SCREEN"),
        ):
            with self.subTest(text=text):
                self.assertEqual(classify_hud(text), expected)

    def test_recorded_clip_can_follow_the_raw_h264_decode_path(self):
        raw = BytesIO()
        with av.open(str(RECORDING)) as incoming, av.open(raw, mode="w", format="h264") as outgoing:
            track = outgoing.add_stream("libx264", rate=12)
            track.width, track.height, track.pix_fmt = 640, 360, "yuv420p"
            track.codec_context.options = {"preset": "ultrafast", "tune": "zerolatency"}
            for index, frame in enumerate(incoming.decode(video=0)):
                for packet in track.encode(frame.reformat(width=640, height=360, format="yuv420p")):
                    outgoing.mux(packet)
                if index >= 11:
                    break
            for packet in track.encode():
                outgoing.mux(packet)
        data = raw.getvalue()
        with closing(h264_images(data[i:i + 727] for i in range(0, len(data), 727))) as images:
            image = next(images)
            self.assertEqual(image.shape, (360, 640, 3))
            self.assertTrue(len(list(images)) >= 5)


class NativeLaunchTests(TestCase):
    def test_server_launch_uses_video_only_and_releases_its_forward(self):
        mirror = AndroidMirror(CaptureSettings(server="scrcpy-server", server_version="5.0.1"))
        session = MirrorSession(mirror, "test-serial")
        with patch.object(mirror, "_adb", side_effect=["", "29292", "", ""]) as adb, \
             patch.object(session, "_chunks", return_value=iter(())), \
             patch("backend.app.mobile_capture.subprocess.Popen") as launch:
            with self.assertRaisesRegex(CaptureError, "stream ended"):
                session._stream_scrcpy()
        command = launch.call_args.args[0]
        self.assertIn("audio=false", command)
        self.assertIn("control=false", command)
        self.assertIn("raw_stream=true", command)
        self.assertEqual(len([word for word in command if word.startswith("scid=")][0].split("=")[1]), 8)
        self.assertIn(("-s", "test-serial", "forward", "--remove", "tcp:29292"), [call.args for call in adb.call_args_list])
    def test_discovers_the_portable_release(self):
        with TemporaryDirectory() as directory, patch("backend.app.mobile_capture.shutil.which", return_value=None):
            root = Path(directory)
            portable = root / ".local" / "android-tools" / "scrcpy-win64-v5.0.1"
            portable.mkdir(parents=True)
            (portable / "adb.exe").touch()
            (portable / "scrcpy-server").touch()
            result = find_android_tools(root, "", "", "")
            self.assertEqual(result, (str(portable / "adb.exe"), str(portable / "scrcpy-server"), "5.0.1"))
            self.assertEqual(find_android_tools(root, "custom-adb", result[1], "6.1"), ("custom-adb", result[1], "6.1"))

    def test_missing_scrcpy_uses_binary_adb_screenshot_path(self):
        mirror = AndroidMirror(CaptureSettings())
        session = MirrorSession(mirror, "test-serial")
        image = artificial_frame()
        ok, png = cv2.imencode(".png", image)
        self.assertTrue(ok)
        with patch.object(mirror, "_adb_output", side_effect=[png.tobytes(), CaptureError("USB disconnected")]) as adb, \
             patch.object(session.stop, "wait", return_value=False):
            session._run()
        self.assertEqual(adb.call_args.args, ("-s", "test-serial", "exec-out", "screencap", "-p"))
        self.assertEqual(session.transport, "snapshots")
        self.assertEqual(session.frames.frame().image.shape, image.shape)
        self.assertIsNotNone(session.frames.preview_jpeg)
        self.assertTrue(session.done.is_set())
        self.assertIn("stopped sending frames", session.error)


class MobileRouteTests(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "GEMINI_API_KEY": "test-key", "GEMINI_MODEL": "test-scout", "GEMINI_LIVE_MODEL": "test-live",
        }))
        directory = self.enterContext(TemporaryDirectory())
        self.app = create_app(Path(directory) / "mobile.sqlite3")
        self.client = self.enterContext(TestClient(self.app))
        self.session = MirrorSession(self.app.state.mobile, "fake-android")
        self.app.state.mobile.current = self.session
        self.frame = self.session.frames.publish(artificial_frame(), monotonic())
        self.root = f"/api/v1/mobile/sessions/{self.session.id}"

    def test_automatic_scouter_serves_a_local_image_without_starting_a_run(self):
        settings = self.client.patch(self.root + "/scouting", json={"automatic": True, "manual_scout": True})
        self.assertEqual(settings.status_code, 200)
        self.assertIsNone(settings.json()["auto_snapshot"])
        image = self.frame.image
        at = self.frame.at + self.session.mirror.settings.stable_seconds + .05
        snapshot = self.session.frames.publish(image, at, automatic=True)
        self.assertEqual(self.client.get(self.root).json()["auto_snapshot"], snapshot.sequence)
        uri = self.root + "/scout-image/"
        response = self.client.get(uri + str(snapshot.sequence))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        captured = cv2.imdecode(np.frombuffer(response.content, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(captured.shape, image.shape)
        self.assertEqual(self.client.get(uri + str(snapshot.sequence + 1)).status_code, 404)
        self.assertEqual(self.client.get("/api/v1/runs").json(), [])

    @staticmethod
    def strategy(x, name):
        phases = ("funnel", "entry", "core", "cleanup")
        orders = [dict(kind="deploy", phase=phase, position=dict(x=x + index * .015, y=.85 - index * .08),
                       after_seconds=index * 10, cue=f"Commit one Dragon for {phase}.", unit="Dragon", quantity=1)
                  for index, phase in enumerate(phases)]
        orders.insert(3, dict(kind="spell", phase="core", position=dict(x=.47, y=.59), after_seconds=24,
                              cue="When the group enters the core.", unit="Rage", quantity=1))
        return dict(entry=dict(x=x, y=.86), orders=orders, threats=["vision-1"],
                    strategy=dict(name=name, approach="Push toward the center.", tradeoff="Longer path to the core.",
                                  fallback="Hold the cleanup troop if the center stalls."))

    def test_generated_army_uses_detected_town_hall_capacity(self):
        from backend.app.agents.gemini import AdvisoryPlan, GeminiScout
        from backend.app.contracts.game import BuildingObservation
        from backend.app.contracts.runs import BattleInventory, BattleProposal
        from backend.app.game.army_capacity import resolve_capacity, troop_spaces
        from backend.app.game.attack import validate_attack
        from datetime import datetime, timezone

        fixture = self.app.state.battle_fixture
        profile = self.app.state.battle_store.get_profile("profile-01")
        observed = BuildingObservation(id="vision-1", building_id="town-hall", town_hall_level=13,
                                       position={"x": .5, "y": .5}, confidence=.95, source="model",
                                       observed_at=datetime.now(timezone.utc))
        inventory = BattleInventory()
        capacity = resolve_capacity(inventory, [observed])
        self.assertEqual(capacity.max_troop_housing, 300)
        seed = self.strategy(.25, "West funnel")
        seed["orders"] = [order for order in seed["orders"] if order["kind"] == "deploy"]
        for order in seed["orders"]:
            order["quantity"] = 4
        plan = GeminiScout._attack_plan(AdvisoryPlan.model_validate(seed), {observed.id: observed},
                                       troop_spaces(capacity.planning_town_hall))
        proposal = BattleProposal(id="proposal", run_id="run", attempt=1, input_version=profile.version,
                                  created_at=datetime.now(timezone.utc), kind="battle", plan=plan)
        self.assertEqual(plan.troop_housing_used, 320)
        self.assertFalse(validate_attack(proposal, profile, [observed], fixture.catalog, inventory).passed)
        self.assertTrue(validate_attack(proposal, profile, [observed], fixture.catalog,
                                        BattleInventory(player_town_hall=15)).passed)

    def test_unknown_town_hall_still_produces_named_armies_when_scout_fails(self):
        primary = self.strategy(.25, "West funnel")
        alternate = self.strategy(.75, "East funnel")
        for candidate in (primary, alternate):
            candidate["threats"] = []
        response = json.dumps({"candidates": [primary, alternate]})
        with patch("backend.app.agents.gemini.genai.Client") as connect:
            generate = connect.return_value.__enter__.return_value.models.generate_content
            generate.side_effect = [SimpleNamespace(text=output) for output in ("bad output", "bad output", response)]
            capture = self.client.post(self.root + "/capture", json={"confirm_coverage": True,
                "inventory": {"spells": {"Rage": 1}}})
            run = self.client.get("/api/v1/runs/" + capture.headers["X-Clash-Run"]).json()
        self.assertEqual(run["status"], "approved", run.get("error"))
        self.assertEqual(run["result"]["observations"], [])
        result = run["result"]
        self.assertIsNone(result["army_capacity"]["enemy_town_hall"])
        self.assertEqual(result["army_capacity"]["source"], "reference")
        self.assertEqual(result["army_capacity"]["max_troop_housing"], 300)
        self.assertEqual(len(result["alternatives"]), 1)
        for plan in [result["plan"], *result["alternatives"]]:
            self.assertEqual(plan["army"], {"Dragon": 4})
            self.assertEqual(plan["troop_housing_used"], 80)
        payload = json.loads(generate.call_args.kwargs["contents"][1])
        self.assertEqual(payload["suggested_army_catalog"]["Dragon"], 20)

    def test_android_capture_uses_the_same_scout_to_reviewer_workflow(self):
        observations = '{"observations":[{"building_id":"town-hall","position":{"x":0.5,"y":0.46},"confidence":0.92}]}'
        primary = self.strategy(.25, "West funnel")
        duplicate = self.strategy(.26, "Nearly identical entry")
        alternate = self.strategy(.75, "East funnel")
        order = json.dumps({"candidates": [primary, duplicate, alternate]})
        with patch("backend.app.agents.gemini.genai.Client") as connect:
            generate = connect.return_value.__enter__.return_value.models.generate_content
            generate.side_effect = [SimpleNamespace(text=observations), SimpleNamespace(text=order)]
            body = {"confirm_coverage": True, "frame": self.frame.sequence,
                    "inventory": {"troops": {"Dragon": 4}, "spells": {"Rage": 1}}}
            capture = self.client.post(self.root + "/capture", json=body)
            self.assertEqual(capture.status_code, 200, capture.text[:300])
            shot = cv2.imdecode(np.frombuffer(capture.content, dtype=np.uint8), cv2.IMREAD_COLOR)
            self.assertEqual(shot.shape, self.frame.image.shape)
            dashboard = self.client.get("/api/v1/runs/" + capture.headers["X-Clash-Run"] + "/dashboard").json()
            self.assertEqual(dashboard["run"]["status"], "approved")
            self.assertTrue(dashboard["run"]["result"]["advisory"])
            result = dashboard["run"]["result"]
            self.assertEqual(result["plan"]["orders"][3]["after_seconds"], 24)
            self.assertEqual([item["strategy"]["name"] for item in result["alternatives"]], ["East funnel"])
            coached = []

            class Coach:
                async def run(self, mirror, plan, emit, audio):
                    coached.append(plan.strategy.name)

            self.app.state.live_coach = Coach()
            with self.client.websocket_connect(self.root + "/coach?strategy_index=1&run_id=" + capture.headers["X-Clash-Run"]) as live:
                self.assertEqual(live.receive()["type"], "websocket.close")
            self.assertEqual(coached, ["East funnel"])
            self.assertEqual({event["stage"] for event in dashboard["activity"]["events"]},
                             {"runner", "scout", "tactician", "critic", "reviewer"})
            self.assertEqual(generate.call_count, 2)
            scout_contents = generate.call_args_list[0].kwargs["contents"]
            self.assertEqual(scout_contents[1].inline_data.data, capture.content)
            self.assertNotIn("fake-android", str(dashboard))
            duplicates = self.client.post(self.root + "/capture", json=body)
            self.assertEqual(duplicates.status_code, 409)
            self.assertEqual(generate.call_count, 2)
        self.assertEqual(self.client.delete(self.root).status_code, 204)
        self.assertEqual(self.client.get(self.root).json()["phase"], "DISCONNECTED")
        self.assertEqual(self.client.post(self.root + "/capture", json={"confirm_coverage": True}).status_code, 409)

    def test_verified_live_hud_persists_usage_without_inventing_an_outcome(self):
        class Coach:
            async def run(self, mirror, plan, emit, audio):
                for _ in range(2):
                    mirror.frames.label("BATTLE_ACTIVE")
                await emit({"type": "status", "phase": "BATTLE_ACTIVE"})
                await emit({"type": "resources", "usage": {"actual": {"total": 50}, "estimated": 0, "latency_ms": 20}})
                for _ in range(2):
                    mirror.frames.label("BATTLE_COMPLETE")
                await emit({"type": "status", "phase": "BATTLE_COMPLETE"})

        self.app.state.live_coach = Coach()
        with self.client.websocket_connect(self.root + "/coach") as live:
            self.assertEqual(live.receive_json()["phase"], "BATTLE_ACTIVE")
            self.assertEqual(live.receive_json()["type"], "recovery")
            self.assertEqual(live.receive_json()["type"], "resources")
            self.assertEqual(live.receive_json()["phase"], "BATTLE_COMPLETE")
            self.assertEqual(live.receive_json()["type"], "recovery")
            self.assertEqual(live.receive()["type"], "websocket.close")
        memory = self.client.get("/api/v1/battle-memory/profile-01?source=live").json()["battles"][0]
        self.assertIsNone(memory["outcome"])
        self.assertEqual(memory["recovery"]["timeline"], [])
        self.assertEqual(memory["latency_ms"], 20)
        self.assertEqual(next(iter(memory["usage"].values()))["actual"]["total"], 50)

    def test_live_route_relays_captions_and_pcm_from_configured_service(self):
        class Coach:
            async def run(self, session, plan, emit, audio):
                await emit({"type": "status", "phase": "BATTLE_ACTIVE"})
                await emit({"type": "caption", "text": "Hold the spell until the group enters the core.", "latency_ms": 30})
                await audio(b"\x01\x00\x02\x00")

        self.app.state.live_coach = Coach()
        with self.client.websocket_connect(self.root + "/coach") as live:
            self.assertEqual(live.receive_json()["phase"], "BATTLE_ACTIVE")
            self.assertEqual(live.receive_json()["type"], "caption")
            self.assertEqual(live.receive_bytes(), b"\x01\x00\x02\x00")

    def test_rejects_advisory_orders_above_the_declared_inventory(self):
        sights = '{"observations":[{"building_id":"town-hall","position":{"x":0.5,"y":0.5},"confidence":0.96}]}'
        candidate = self.strategy(.2, "West funnel")
        candidate["orders"][0]["quantity"] = 9
        candidate["orders"] = candidate["orders"][:1]
        order = json.dumps({"candidates": [candidate]})
        with patch("backend.app.agents.gemini.genai.Client") as connect:
            generate = connect.return_value.__enter__.return_value.models.generate_content
            generate.side_effect = [SimpleNamespace(text=sights)] + [SimpleNamespace(text=order)] * 3
            result = self.client.post(self.root + "/capture", json={
                "confirm_coverage": True, "inventory": {"troops": {"Dragon": 4}},
            })
        self.assertEqual(result.status_code, 200)
        state = self.client.get("/api/v1/runs/" + result.headers["X-Clash-Run"]).json()
        self.assertEqual(state["status"], "rejected")
        codes = {item["code"] for item in state["validation"]["issues"]} if state.get("validation") else {
            issue["code"] for event in self.client.get("/api/v1/runs/" + result.headers["X-Clash-Run"] + "/events").json()["events"]
            if event["kind"] == "validation_completed" for issue in event["data"]["issues"]
        }
        self.assertTrue({"INCOMPLETE_ATTACK_SEQUENCE", "INVENTORY_MISMATCH"}.issubset(codes))
        self.assertEqual(generate.call_count, 4)


class LiveAdapterTests(IsolatedAsyncioTestCase):
    async def test_unknown_screen_does_not_send_cloud_frames(self):
        from backend.app.mobile_capture import AndroidMirror

        coach = LiveCoach("key", "model")
        mirror = MirrorSession(AndroidMirror(CaptureSettings()), "test-serial")
        mirror.frames.publish(artificial_frame())
        sent = []

        class Session:
            async def send_realtime_input(self, **data):
                sent.append(data)

            async def receive(self):
                await asyncio.sleep(10)
                yield None

        async def emit(message):
            if message["type"] == "resources":
                mirror.stop.set()

        await asyncio.wait_for(coach._exchange(Session(), mirror, emit, None), timeout=2)
        self.assertEqual(sent, [])

    async def test_cloud_denial_keeps_usb_running(self):
        from backend.app.mobile_capture import AndroidMirror

        coach = LiveCoach("key", "model", budget=1)
        mirror = MirrorSession(AndroidMirror(CaptureSettings()), "test-serial")
        messages = []

        async def emit(message):
            messages.append(message)

        with patch.object(coach, "_run", side_effect=ResourceDenied("Battle token budget exhausted.")):
            await coach.run(mirror, None, emit, None)
        self.assertEqual(messages[0]["operating"], "local-only")
        self.assertEqual(messages[1]["phase"], "LOCAL_ONLY")
        self.assertFalse(mirror.stop.is_set())

    async def test_samples_one_frame_and_relays_the_models_turn(self):
        sent = await self._check_coaching_turn("test-live")
        self.assertEqual([list(message) for message in sent], [["video"], ["text"]])
        self.assertEqual(sent[0]["video"].mime_type, "image/jpeg")

    async def test_gemini_38_sends_the_image_and_prompt_in_one_turn(self):
        sent = await self._check_coaching_turn("models/gemini-3.8-live")
        self.assertEqual(len(sent), 1)
        self.assertTrue(sent[0]["turn_complete"])
        image, prompt = sent[0]["turns"].parts
        self.assertEqual(image.inline_data.mime_type, "image/jpeg")
        self.assertTrue(image.inline_data.data)
        self.assertIn("current battle frame", prompt.text)

    async def _check_coaching_turn(self, model):
        mirror = MirrorSession(AndroidMirror(CaptureSettings()), "test-serial")
        mirror.frames.publish(artificial_frame())
        mirror.frames.label("BATTLE_ACTIVE")
        mirror.frames.label("BATTLE_ACTIVE")
        responses = asyncio.Queue()
        sent = []
        transcript = []
        audio = []

        class Session:
            async def send_realtime_input(self, **modalities):
                sent.append(modalities)
                if "text" in modalities:
                    await self.respond()

            async def send_client_content(self, **turn):
                sent.append(turn)
                await self.respond()

            async def respond(self):
                turn = SimpleNamespace(parts=[SimpleNamespace(inline_data=SimpleNamespace(
                    data=b"\x01\x00", mime_type="audio/pcm;rate=24000"))])
                content = SimpleNamespace(
                    interrupted=False, model_turn=turn, output_transcription=SimpleNamespace(text="Use the opening."),
                    turn_complete=True,
                )
                usage = SimpleNamespace(prompt_token_count=80, response_token_count=20, total_token_count=100)
                await responses.put(SimpleNamespace(server_content=None, usage_metadata=usage))
                await responses.put(SimpleNamespace(server_content=content, usage_metadata=usage))

            async def receive(self):
                yield await responses.get()

        async def emit(payload):
            transcript.append(payload)
            if payload["type"] == "turn_complete":
                mirror.stop.set()

        async def playback(data):
            audio.append(data)

        coach = LiveCoach("test-key", model)
        metrics = LiveMetrics(coach, Budget())
        await asyncio.wait_for(coach._exchange(Session(), mirror, emit, playback, metrics), timeout=3)
        self.assertEqual(metrics.ledger.turns, 1)
        self.assertEqual(metrics.transmitted, 1)
        self.assertEqual(metrics.ledger.actual["total"], 100)
        self.assertEqual(metrics.budget.used, 100)
        self.assertEqual(next(message for message in transcript if message["type"] == "caption")["text"], "Use the opening.")
        self.assertEqual(audio, [b"\x01\x00"])
        return sent
