"""Read-only scrcpy server and bounded Android frame selection."""

from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
import re
import shutil
import socket
import subprocess
from threading import Event, Lock, Thread
from time import monotonic
from typing import Literal
from uuid import uuid4

import av
import cv2
import numpy as np

Screen = Literal["UNKNOWN_SCREEN", "HOME_VILLAGE", "WAR_MAP", "SCOUTING", "BATTLE_ACTIVE", "BATTLE_COMPLETE"]
UNKNOWN: Screen = "UNKNOWN_SCREEN"


class CaptureError(RuntimeError):
    pass


@dataclass(frozen=True)
class CaptureSettings:
    adb: str = "adb"
    server: str = ""
    server_version: str = ""
    tesseract: str = "tesseract"
    ocr_language: str = "eng"
    stable_seconds: float = 1.2
    motion_limit: float = 3.0
    sharpness_floor: float = 25.0
    cooldown: float = 10.0
    frame_age: float = 15.0


@dataclass(frozen=True)
class Frame:
    sequence: int
    at: float
    image: np.ndarray
    signature: np.ndarray
    sharpness: float
    brightness: float

    def jpeg(self, quality: int, max_width: int | None = None) -> bytes:
        image = self.image
        height, width = image.shape[:2]
        if max_width and width > max_width:
            image = cv2.resize(image, (max_width, round(height * max_width / width)), interpolation=cv2.INTER_AREA)
        success, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not success:
            raise CaptureError("The Android frame could not be encoded.")
        return data.tobytes()


def classify_hud(text: str) -> Screen:
    words = " ".join(re.findall(r"[a-z0-9]+", text.lower()))
    if "battle over" in words or ("total damage" in words and "return home" in words):
        return "BATTLE_COMPLETE"
    if "end battle" in words or "surrender" in words:
        return "BATTLE_ACTIVE"
    if "return to war map" in words or "end scout" in words or ("scouting" in words and "war map" in words):
        return "SCOUTING"
    if "war map" in words or ("war details" in words and "battle day" in words):
        return "WAR_MAP"
    if "find a match" in words or ("attack" in words and "shop" in words):
        return "HOME_VILLAGE"
    return UNKNOWN


def read_hud(image: np.ndarray, settings: CaptureSettings) -> Screen:
    height, width = image.shape[:2]
    if width < height:
        return UNKNOWN
    regions = (image[:round(height * .21)], image[round(height * .78):])
    strips = [cv2.resize(region, (1100, 230), interpolation=cv2.INTER_AREA) for region in regions]
    gray = cv2.cvtColor(np.vstack(strips), cv2.COLOR_BGR2GRAY)
    ok, png = cv2.imencode(".png", gray)
    if not ok:
        return UNKNOWN
    try:
        result = subprocess.run(
            [settings.tesseract, "stdin", "stdout", "-l", settings.ocr_language, "--psm", "11"],
            input=png.tobytes(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=3,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return classify_hud(result.stdout.decode("utf-8", errors="replace"))
    except (OSError, subprocess.SubprocessError):
        return UNKNOWN


class FrameBuffer:
    """One latest source frame and one signature for duplicate detection."""

    def __init__(self, settings: CaptureSettings):
        self.settings = settings
        self.lock = Lock()
        self.latest: Frame | None = None
        self.stable_since = 0.0
        self.screen: Screen = UNKNOWN
        self.battle_epoch = 0
        self.new_battle = True
        self.screen_candidate: Screen = UNKNOWN
        self.matches = 0
        self.scout_confirmed = False
        self.last_capture: Frame | None = None
        self.preview_sequence = 0
        self.preview_jpeg: bytes | None = None

    def publish(self, image: np.ndarray, at: float | None = None) -> Frame:
        at = monotonic() if at is None else at
        height, width = image.shape[:2]
        field = image[round(height * .2):round(height * .8), round(width * .08):round(width * .92)]
        field = cv2.resize(field, (192, 108), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(field, cv2.COLOR_BGR2GRAY)
        signature = cv2.resize(cv2.GaussianBlur(gray, (5, 5), 0), (64, 36), interpolation=cv2.INTER_AREA)
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        brightness = float(gray.mean())
        with self.lock:
            previous = self.latest
            if previous is None or previous.image.shape != image.shape or previous.at + 2 < at or (
                cv2.absdiff(previous.signature, signature).mean() > self.settings.motion_limit
            ):
                self.stable_since = at
            self.latest = Frame(previous.sequence + 1 if previous else 1, at, image, signature, sharpness, brightness)
            return self.latest

    def label(self, screen: Screen) -> None:
        with self.lock:
            self.matches = self.matches + 1 if self.screen_candidate == screen else 1
            self.screen_candidate = screen
            if self.matches >= 2:
                if screen in {"HOME_VILLAGE", "WAR_MAP", "BATTLE_ACTIVE", "BATTLE_COMPLETE"} or (
                    self.screen == "SCOUTING" and screen == UNKNOWN
                ):
                    self.scout_confirmed = False
                if screen in {"HOME_VILLAGE", "WAR_MAP", "SCOUTING", "BATTLE_COMPLETE"}:
                    self.new_battle = True
                elif screen == "BATTLE_ACTIVE" and self.new_battle:
                    self.battle_epoch += 1
                    self.new_battle = False
                self.screen = screen

    def frame(self) -> Frame | None:
        with self.lock:
            return self.latest

    def _suitable(self, now: float) -> tuple[bool, bool]:
        frame = self.latest
        if not frame or now - frame.at > self.settings.frame_age:
            return False, False
        stable = frame.at - self.stable_since >= self.settings.stable_seconds
        quality = frame.image.shape[1] >= 640 and frame.sharpness >= self.settings.sharpness_floor and 18 < frame.brightness < 241
        return stable, quality

    def status(self, auto: bool, now: float | None = None) -> dict:
        now = monotonic() if now is None else now
        with self.lock:
            stable, quality = self._suitable(now)
            frame = self.latest
            screen = "SCOUTING" if self.scout_confirmed else self.screen
            candidate = auto and screen == "SCOUTING" and quality and stable
            duplicate = frame is not None and self._duplicate(frame)
            if frame is None:
                phase = "CONNECTED"
            elif auto and screen == "SCOUTING" and not candidate:
                phase = "WAITING_FOR_STABLE_FRAME"
            elif candidate and not duplicate:
                phase = "WAITING_FOR_FULL_BASE"
            elif candidate:
                phase = "BASE_CAPTURED"
            else:
                phase = screen
            return {
                "phase": phase, "screen": screen, "battle_epoch": self.battle_epoch, "stable": stable, "quality": quality,
                "coverage": "confirmation_required" if candidate and not duplicate else "unknown",
                "frame": frame.sequence if frame else None, "duplicate": duplicate,
                "width": frame.image.shape[1] if frame else None, "height": frame.image.shape[0] if frame else None,
            }

    def _duplicate(self, frame: Frame) -> bool:
        captured = self.last_capture
        return captured is not None and float(cv2.absdiff(frame.signature, captured.signature).mean()) <= self.settings.motion_limit * 2

    def capture(self, sequence: int | None, confirm: bool, automatic: bool, reanalyze: bool, now: float | None = None) -> Frame:
        now = monotonic() if now is None else now
        with self.lock:
            frame = self.latest
            if frame is None or now - frame.at > self.settings.frame_age:
                raise CaptureError("No current Android frame. Reconnect or upload a screenshot.")
            if not confirm:
                raise CaptureError("Confirm that the whole base is visible before capture.")
            if sequence is not None and frame.sequence - sequence > 65:
                raise CaptureError("The preview has moved on. Confirm coverage on the current frame.")
            if automatic:
                stable, quality = self._suitable(now)
                if not (stable and quality and (self.screen == "SCOUTING" or self.scout_confirmed)):
                    raise CaptureError("Wait for a stable Scout screen or use manual capture.")
            if not reanalyze and self.last_capture is not None:
                if self._duplicate(frame):
                    raise CaptureError("This base was already captured. Choose Reanalyze to submit it again.")
                if now - self.last_capture.at < self.settings.cooldown:
                    raise CaptureError("Wait for the capture cooldown before scouting a different base.")
            return frame

    def mark_captured(self, frame: Frame) -> None:
        with self.lock:
            self.last_capture = frame


def h264_images(chunks):
    codec = av.CodecContext.create("h264", "r")
    for chunk in chunks:
        for packet in codec.parse(chunk):
            for decoded in codec.decode(packet):
                yield decoded.to_ndarray(format="bgr24")


class AndroidMirror:
    def __init__(self, settings: CaptureSettings):
        self.settings = settings
        self.lock = Lock()
        self.current: MirrorSession | None = None

    def _adb(self, *args: str, timeout: int = 6) -> str:
        try:
            result = subprocess.run(
                [self.settings.adb, *args], capture_output=True, check=True, timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return result.stdout.decode("utf-8", errors="replace")
        except (OSError, subprocess.SubprocessError):
            raise CaptureError("ADB could not reach the Android device. Check Android platform-tools and USB debugging.") from None

    def devices(self) -> list[dict[str, str]]:
        devices = []
        for line in self._adb("devices", "-l").splitlines():
            match = re.match(r"^([A-Za-z0-9_.:\-]+)\s+(device|unauthorized|offline)\b(.*)$", line)
            if match:
                serial, state, description = match.groups()
                model = re.search(r"(?:^|\s)model:([A-Za-z0-9_.\-]+)", description)
                devices.append({"serial": serial, "state": state, "name": model[1].replace("_", " ") if model else "Android device"})
        return devices

    def start(self, serial: str):
        if not Path(self.settings.server).is_file() or not re.fullmatch(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?", self.settings.server_version):
            raise CaptureError("Set SCRCPY_SERVER to the scrcpy-server file and SCRCPY_VERSION to its exact release version.")
        if not any(device["serial"] == serial and device["state"] == "device" for device in self.devices()):
            raise CaptureError("Authorize USB debugging on the connected Android device.")
        with self.lock:
            if self.current and not self.current.done.is_set():
                raise CaptureError("Disconnect the current Android session first.")
            self.current = MirrorSession(self, serial)
            self.current.start()
            return self.current

    def get(self, session_id: str):
        with self.lock:
            if self.current is None or self.current.id != session_id:
                raise CaptureError("The Android session has expired. Connect again.")
            return self.current

    def close(self) -> None:
        with self.lock:
            session = self.current
        if session is not None:
            session.close()
            if session.worker.is_alive():
                session.worker.join(timeout=7)


class MirrorSession:
    def __init__(self, mirror: AndroidMirror, serial: str):
        self.mirror = mirror
        self.serial = serial
        self.id = uuid4().hex
        self.frames = FrameBuffer(mirror.settings)
        self.auto = False
        self.stop = Event()
        self.done = Event()
        self.capture_lock = Lock()
        self.error: str | None = None
        self.coaching = False
        self.live_budget = None
        self.live_budget_epoch = 0
        self.last_viewed = monotonic()
        self.ocr = shutil.which(mirror.settings.tesseract) is not None
        self.worker = Thread(target=self._run, daemon=True, name="scrcpy-video")

    def start(self) -> None:
        self.worker.start()
        if self.ocr:
            Thread(target=self._classify, daemon=True, name="scout-screen-ocr").start()

    def close(self) -> None:
        self.stop.set()

    def view(self, touch: bool = True) -> dict:
        if touch:
            self.last_viewed = monotonic()
        state = self.frames.status(self.auto)
        if self.stop.is_set() or self.done.is_set():
            state["phase"] = "DISCONNECTED"
        return {"id": self.id, "auto": self.auto, "ocr": self.ocr, "error": self.error, **state}

    def _classify(self) -> None:
        last = 0
        while not self.stop.wait(.55) and not self.done.is_set():
            frame = self.frames.frame()
            if frame and frame.sequence != last:
                last = frame.sequence
                self.frames.label(read_hud(frame.image, self.mirror.settings))

    def _run(self) -> None:
        adb = self.mirror._adb
        scid = f"{int(self.id[:8], 16) & 0x7fffffff:08x}"
        port = ""
        jar = f"/data/local/tmp/clashcommand-{scid}.jar"
        process = None
        try:
            adb("-s", self.serial, "push", self.mirror.settings.server, jar, timeout=25)
            if self.stop.is_set():
                return
            port = adb("-s", self.serial, "forward", "tcp:0", f"localabstract:scrcpy_{scid}").strip()
            if not port.isdigit() or not 0 < int(port) < 65536:
                raise CaptureError("ADB did not allocate a local port for scrcpy.")
            if self.stop.is_set():
                return
            process = subprocess.Popen(
                [self.mirror.settings.adb, "-s", self.serial, "shell", f"CLASSPATH={jar}",
                 "app_process", "/", "com.genymobile.scrcpy.Server", self.mirror.settings.server_version,
                 f"scid={scid}", "tunnel_forward=true", "raw_stream=true", "audio=false",
                 "control=false", "video_codec=h264", "max_size=1920", "max_fps=24", "cleanup=false"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            for image in h264_images(self._chunks(int(port), process)):
                if self.stop.is_set():
                    break
                frame = self.frames.publish(image)
                if frame.sequence % 2 == 1:
                    preview = frame.jpeg(82, max_width=1120)
                    with self.frames.lock:
                        self.frames.preview_sequence = frame.sequence
                        self.frames.preview_jpeg = preview
            if not self.stop.is_set():
                self.error = "The Android video stream ended. Check the cable and reconnect."
        except CaptureError as exc:
            self.error = str(exc)
        except (OSError, av.error.FFmpegError, cv2.error):
            self.error = "The scrcpy video stream could not be decoded. Check the server version and reconnect."
        finally:
            self.done.set()
            self.stop.set()
            if process is not None and process.poll() is None:
                process.terminate()
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=2)
                if process.poll() is None:
                    process.kill()
                    with suppress(subprocess.TimeoutExpired):
                        process.wait(timeout=2)
            if port.isdigit():
                with suppress(CaptureError):
                    adb("-s", self.serial, "forward", "--remove", f"tcp:{port}")
            with suppress(CaptureError):
                adb("-s", self.serial, "shell", "rm", "-f", jar)

    def _chunks(self, port: int, process: subprocess.Popen):
        deadline = monotonic() + 15
        received = False
        while not self.stop.is_set() and process.poll() is None and monotonic() - self.last_viewed < 45:
            if not received and monotonic() > deadline:
                raise CaptureError("scrcpy sent no video. Unlock the device and check SCRCPY_VERSION.")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1) as channel:
                    while not self.stop.is_set() and process.poll() is None and monotonic() - self.last_viewed < 45:
                        try:
                            data = channel.recv(65536)
                        except TimeoutError:
                            if not received and monotonic() > deadline:
                                break
                            continue
                        if not data:
                            break
                        received = True
                        yield data
            except (ConnectionError, TimeoutError):
                if received:
                    return
            if received:
                return
            self.stop.wait(.15)
