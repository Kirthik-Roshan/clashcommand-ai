"""Feed a local gameplay clip into the production Gemini Live coach without USB."""

import argparse
import asyncio
import json
import os
from pathlib import Path

import cv2
from dotenv import dotenv_values

from backend.app.ai_resources import ResourceManager
from backend.app.live_sampling import SamplingSettings
from backend.app.mobile_capture import AndroidMirror, CaptureSettings, MirrorSession
from backend.app.mobile_live import LiveCoach


class DiagnosticCoach(LiveCoach):
    async def _run(self, *args):
        try:
            await super()._run(*args)
        except Exception as exc:
            close = getattr(exc, "rcvd", None)
            reason = getattr(close, "reason", "").replace(self.key, "[redacted]")
            print(json.dumps({"failure": type(exc).__name__, "close_code": getattr(close, "code", None),
                              "reason": reason, "turn_expired": "Live turn expired" in str(exc)}), flush=True)
            raise


async def check(args) -> int:
    config = dotenv_values(Path(__file__).resolve().parents[1] / ".env")

    def setting(name, default=""):
        return os.environ.get(name, config.get(name) or default)

    key = setting("GEMINI_API_KEY") or setting("GOOGLE_API_KEY")
    model = setting("GEMINI_LIVE_MODEL")
    if not key or not model:
        raise SystemExit("Gemini Live configuration is missing.")
    resources = ResourceManager(json.loads(setting("GEMINI_MODEL_LIMITS", "{}")),
                                int(setting("GEMINI_REST_SLOTS", "2")), int(setting("GEMINI_LIVE_SLOTS", "1")))
    sampling = SamplingSettings(*(float(setting(name, default)) for name, default in (
        ("LIVE_DUPLICATE_THRESHOLD", "1"), ("LIVE_NORMAL_THRESHOLD", "4"), ("LIVE_HIGH_THRESHOLD", "12"),
    )))
    coach = DiagnosticCoach(key, model, sampling, resources, int(setting("LIVE_BATTLE_TOKEN_BUDGET", "0")),
                            int(setting("LIVE_FRAME_TOKEN_ESTIMATE", "256")), int(setting("LIVE_TURN_TOKEN_RESERVE", "256")),
                            setting("LIVE_USAGE_CUMULATIVE", "0") == "1")
    replay = MirrorSession(AndroidMirror(CaptureSettings()), "replay")
    player = cv2.VideoCapture(str(args.replay))
    if not player.isOpened():
        raise SystemExit("Could not decode the replay.")
    player.set(cv2.CAP_PROP_POS_MSEC, args.start * 1000)
    connected = asyncio.Event()
    stats = {"frames_sent": 0, "audio_bytes": 0, "turns": 0, "latencies_ms": []}
    caption = []
    failed = False

    async def emit(event):
        nonlocal failed
        kind = event["type"]
        if kind == "status":
            if event["phase"] == "WAITING_FOR_BATTLE":
                connected.set()
            if event["phase"] == "LOCAL_ONLY":
                failed = True
            print(json.dumps(event), flush=True)
        elif kind == "caption":
            caption.append(event["text"])
            if event["latency_ms"] is not None:
                stats["latencies_ms"].append(event["latency_ms"])
        elif kind == "turn_complete":
            stats["turns"] += 1
            print(json.dumps({"caption": "".join(caption)}), flush=True)
            caption.clear()
        elif kind == "resources":
            stats["frames_sent"] = event["transmitted"]

    async def audio(data):
        stats["audio_bytes"] += len(data)

    async def feed():
        await connected.wait()
        start = asyncio.get_running_loop().time()
        while (offset := asyncio.get_running_loop().time() - start) < args.seconds:
            player.set(cv2.CAP_PROP_POS_MSEC, (args.start + offset) * 1000)
            ok, frame = await asyncio.to_thread(player.read)
            if not ok:
                break
            replay.frames.publish(frame)
            replay.frames.label("BATTLE_ACTIVE")
            await asyncio.sleep(.32)
        await asyncio.sleep(1)
        replay.done.set()

    print(json.dumps({"model": model, "start": args.start, "seconds": args.seconds, "fixed": args.fixed}), flush=True)
    feeder = asyncio.create_task(feed())
    try:
        async with asyncio.timeout(args.seconds + 20):
            await coach.run(replay, None, emit, audio, fixed=args.fixed)
    finally:
        feeder.cancel()
        await asyncio.gather(feeder, return_exceptions=True)
        player.release()
        print(json.dumps(stats | {"unfinished_caption": "".join(caption)}), flush=True)
    return int(failed or not stats["frames_sent"] or not stats["audio_bytes"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("replay", type=Path)
    parser.add_argument("--start", type=float, default=0)
    parser.add_argument("--seconds", type=float, default=25)
    parser.add_argument("--fixed", action="store_true")
    args = parser.parse_args()
    if not args.start >= 0 or not 0 < args.seconds <= 180:
        parser.error("Use a nonnegative offset and a replay duration from 0 to 180 seconds.")
    raise SystemExit(asyncio.run(check(args)))
