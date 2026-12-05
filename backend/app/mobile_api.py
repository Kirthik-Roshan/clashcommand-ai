import asyncio
from datetime import datetime, timezone
from uuid import uuid4
from contextlib import suppress
from time import monotonic
from typing import Annotated, Callable
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response, StreamingResponse
from pydantic import Field, StringConstraints

from .battle_memory import BattleExperience
from .game.recovery import checkpoints, observe_hud
from .contracts.game import Contract
from .contracts.runs import BattleInventory, BattleResult, BattleRunRequest, RunView
from .db import RecordNotFound
from .mobile_capture import CaptureError, Frame, MirrorSession
from .submission import Screenshot

router = APIRouter(prefix="/api/v1/mobile")


class DeviceSelection(Contract):
    serial: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:\-]+$", max_length=100)]


class ScoutSettings(Contract):
    automatic: bool
    manual_scout: bool = False


class CaptureRequest(Contract):
    confirm_coverage: bool
    automatic: bool = False
    reanalyze: bool = False
    analyze: bool = True
    frame: int | None = Field(default=None, ge=1)
    inventory: BattleInventory = Field(default_factory=BattleInventory)


def _session(request: Request | WebSocket, session_id: str) -> MirrorSession:
    try:
        return request.app.state.mobile.get(session_id)
    except CaptureError as exc:
        raise HTTPException(404, detail={"code": "MOBILE_SESSION_EXPIRED", "message": str(exc)}) from None


@router.get("/devices")
def devices(request: Request) -> dict:
    mirror = request.app.state.mobile
    error = None
    items = []
    try:
        items = mirror.devices()
    except CaptureError as exc:
        error = str(exc)
    return {
        "devices": items, "error": error,
        "scout_configured": request.app.state.scout is not None,
        "live_configured": request.app.state.live_coach is not None,
    }


@router.post("/sessions", status_code=201)
def connect(selection: DeviceSelection, request: Request) -> dict:
    try:
        return request.app.state.mobile.start(selection.serial).view()
    except CaptureError as exc:
        raise HTTPException(409, detail={"code": "ANDROID_UNAVAILABLE", "message": str(exc)}) from None


@router.get("/sessions/{session_id}")
def status(session_id: str, request: Request) -> dict:
    return _session(request, session_id).view()


@router.delete("/sessions/{session_id}", status_code=204)
def disconnect(session_id: str, request: Request) -> Response:
    _session(request, session_id).close()
    return Response(status_code=204)


@router.patch("/sessions/{session_id}/scouting")
def scout_settings(session_id: str, body: ScoutSettings, request: Request) -> dict:
    session = _session(request, session_id)
    session.auto = body.automatic
    session.frames.set_manual_scout(body.automatic and body.manual_scout)
    return session.view()


@router.get("/sessions/{session_id}/video")
async def video(session_id: str, request: Request) -> StreamingResponse:
    session = _session(request, session_id)

    async def frames():
        sequence = 0
        while not session.stop.is_set() and not session.done.is_set():
            session.last_viewed = monotonic()
            with session.frames.lock:
                number = session.frames.preview_sequence
                data = session.frames.preview_jpeg
            if data and number != sequence:
                sequence = number
                yield b"--android\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n"
            await asyncio.sleep(.04)

    return StreamingResponse(frames(), media_type="multipart/x-mixed-replace;boundary=android",
                             headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/sessions/{session_id}/scout-image/{sequence}", response_class=Response)
def scout_image(session_id: str, sequence: int, request: Request) -> Response:
    session = _session(request, session_id)
    frame = session.frames.automatic_image(sequence)
    if frame is None or session.stop.is_set():
        raise HTTPException(404, detail={"code": "SCOUT_IMAGE_UNAVAILABLE", "message": "This Scout screenshot is unavailable."})
    return Response(content=scout_jpeg(frame), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


def scout_jpeg(frame: Frame) -> bytes:
    content = frame.jpeg(96)
    return frame.jpeg(89) if len(content) > 5 * 1024 * 1024 else content


@router.post("/sessions/{session_id}/capture", response_class=Response)
def capture(session_id: str, options: CaptureRequest, request: Request, tasks: BackgroundTasks) -> Response:
    session = _session(request, session_id)
    headers = {"Cache-Control": "no-store"}
    with session.capture_lock:
        try:
            if session.stop.is_set() or session.done.is_set():
                raise CaptureError("Android is disconnected. Reconnect before capturing.")
            frame = session.frames.capture(options.frame, options.confirm_coverage, options.automatic, options.reanalyze)
            content = scout_jpeg(frame)
        except CaptureError as exc:
            raise HTTPException(409, detail={"code": "FRAME_UNAVAILABLE", "message": str(exc)}) from None
        if options.analyze:
            battle = BattleRunRequest(
                kind="battle", mode="gemini", strategy="advisory",
                profile={"id": "profile-01", "version": 1}, inventory=options.inventory,
            )
            started = request.app.state.queue_scout(battle, Screenshot(content, "image/jpeg"), tasks, request.app)
            headers["X-Clash-Run"] = started.run_id
        if options.analyze:
            session.frames.mark_captured(frame)
    return Response(content=content, media_type="image/jpeg", headers=headers)


@router.websocket("/sessions/{session_id}/coach")
async def coach(session_id: str, socket: WebSocket, run_id: str | None = None, mode: str = "adaptive",
                strategy_index: int = 0) -> None:
    origin = socket.headers.get("origin")
    if origin and urlsplit(origin).netloc != socket.headers.get("host"):
        await socket.close(code=1008)
        return
    await socket.accept()
    try:
        session = _session(socket, session_id)
    except HTTPException:
        await socket.send_json({"type": "error", "message": "Connect an Android device first."})
        await socket.close()
        return
    service = socket.app.state.live_coach
    if service is None or session.stop.is_set() or session.done.is_set() or session.frames.frame() is None:
        await socket.send_json({"type": "error", "message": "Connect an Android video feed and configure GEMINI_LIVE_MODEL and GEMINI_API_KEY."})
        await socket.close()
        return
    if session.coaching:
        await socket.send_json({"type": "error", "message": "This Android session already has a live coach."})
        await socket.close()
        return
    plan = None
    profile_id = "profile-01"
    if run_id:
        get_run: Callable[[str], RunView] = socket.app.state.get_run
        with suppress(RecordNotFound):
            run = get_run(run_id)
            result = run.result
            if isinstance(result, BattleResult) and result.advisory:
                choices = [result.plan, *result.alternatives]
                if not 0 <= strategy_index < len(choices):
                    await socket.send_json({"type": "error", "message": "Select an approved attack strategy before coaching."})
                    await socket.close(code=1008)
                    return
                plan = choices[strategy_index]
                profile_id = run.input.id

    store = socket.app.state.battle_store
    record = None
    initial_recovery = checkpoints(plan)
    announced = False
    connection_id = uuid4().hex
    memory_lock = asyncio.Lock()

    async def report(payload):
        await socket.send_json(payload)
        async with memory_lock:
            await update_memory(payload)

    async def update_memory(payload):
        nonlocal record, announced
        if not announced and payload.get("phase") == "WAITING_FOR_BATTLE":
            announced = True
            await socket.send_json({"type": "recovery", "recovery": initial_recovery.model_dump(mode="json")})
        view = session.view(touch=False)
        screen = view["screen"]
        if screen == "BATTLE_ACTIVE" and record is None:
            battle_id = f"{session.id}-{view['battle_epoch']}"
            try:
                record = await asyncio.to_thread(store.battle_experience, profile_id, battle_id)
            except RecordNotFound:
                record = BattleExperience(id=battle_id, profile_id=profile_id, source="live",
                                          observation_source="Android HUD recognition", recovery=initial_recovery)
            observe_hud(record.recovery, screen)
            await asyncio.to_thread(store.save_battle_experience, record)
            await socket.send_json({"type": "recovery", "recovery": record.recovery.model_dump(mode="json")})
        if record is None:
            return
        if observe_hud(record.recovery, screen):
            await socket.send_json({"type": "recovery", "recovery": record.recovery.model_dump(mode="json")})
        if payload.get("type") == "resources":
            record.usage[connection_id] = payload["usage"]
            record.latency_ms = payload["usage"].get("latency_ms")
        record.updated_at = datetime.now(timezone.utc)
        if payload.get("type") == "resources" or screen == "BATTLE_COMPLETE":
            await asyncio.to_thread(store.save_battle_experience, record)

    async def client_closed():
        while True:
            message = await socket.receive()
            if message["type"] == "websocket.disconnect" or message.get("text") == "stop":
                return

    session.coaching = True
    session.frames.set_manual_scout(False)
    tasks = [asyncio.create_task(client_closed()), asyncio.create_task((service.run(session, plan, report, socket.send_bytes, fixed=True) if mode == "fixed"
                                                    else service.run(session, plan, report, socket.send_bytes)))]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except (WebSocketDisconnect, OSError):
        pass
    except Exception:
        with suppress(WebSocketDisconnect, RuntimeError):
            await socket.send_json({"type": "error", "message": "Gemini Live ended unexpectedly. Check the configured model, API access, and quota."})
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        session.coaching = False
        if record is not None:
            record.updated_at = datetime.now(timezone.utc)
            await asyncio.to_thread(store.save_battle_experience, record)
        with suppress(RuntimeError, WebSocketDisconnect):
            await socket.close()
