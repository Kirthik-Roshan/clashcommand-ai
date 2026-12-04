"""Process-local Gemini admission control with separate REST and Live lanes."""

from collections import defaultdict, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import Lock
from time import monotonic

from .ai_usage import UsageLedger


class ResourceDenied(RuntimeError):
    pass


@dataclass
class Budget:
    limit: int = 0
    used: int = 0

    def charge(self, tokens: int) -> None:
        if self.limit and self.used + tokens > self.limit:
            raise ResourceDenied("Battle token budget exhausted.")
        self.used += tokens


@dataclass
class Reservation:
    at: float
    tokens: int
    request: bool


@dataclass
class Lane:
    window: deque = field(default_factory=deque)
    day: object = None
    daily: int = 0
    failures: int = 0
    blocked_until: float = 0.0
    denials: int = 0


class ResourceManager:
    def __init__(self, models=None, rest_slots=2, live_slots=1, clock=monotonic, pricing=None):
        self.models = models or {}
        self.pricing = pricing or {}
        self.rest_usage = defaultdict(UsageLedger)
        self.slots = {"rest": rest_slots, "live": live_slots, "live-connect": live_slots}
        self.clock = clock
        self.lock = Lock()
        self.active = defaultdict(int)
        self.lanes = defaultdict(Lane)

    def _reserve(self, channel, model, tokens, request, budget):
        now = self.clock()
        lane = self.lanes[channel, model]
        limits = self.models.get("live" if channel == "live-connect" else channel, {}).get(model, {})
        today = datetime.now(timezone.utc).date()
        if lane.day != today:
            lane.day, lane.daily = today, 0
        while lane.window and lane.window[0].at <= now - 60:
            lane.window.popleft()
        try:
            if now < lane.blocked_until:
                raise ResourceDenied("Gemini circuit is cooling down.")
            if request and limits.get("rpm") and sum(x.request for x in lane.window) >= limits["rpm"]:
                raise ResourceDenied("Model request rate reached.")
            if request and limits.get("daily") and lane.daily >= limits["daily"]:
                raise ResourceDenied("Daily model request limit reached.")
            if limits.get("tpm") and sum(x.tokens for x in lane.window) + tokens > limits["tpm"]:
                raise ResourceDenied("Model token rate reached.")
            if budget is not None:
                budget.charge(tokens)
        except ResourceDenied:
            lane.denials += 1
            raise
        entry = Reservation(now, tokens, request)
        lane.window.append(entry)
        lane.daily += int(request)
        if channel == "rest" and request:
            self.rest_usage[model].requests += 1
        return entry

    @contextmanager
    def admit(self, channel, model, tokens=0, critical=False):
        with self.lock:
            slots = self.slots[channel]
            # Preserve an admission slot for urgent REST observations, and isolate Live.
            capacity = max(1, slots - 1) if channel == "rest" and not critical else slots
            if self.active[channel] >= capacity:
                self.lanes[channel, model].denials += 1
                raise ResourceDenied("Gemini concurrency limit reached.")
            entry = self._reserve("live" if channel == "live-connect" else channel, model, tokens, channel != "live", None)
            self.active[channel] += 1
        try:
            yield entry
        finally:
            with self.lock:
                self.active[channel] -= 1

    def live_tokens(self, model, tokens, budget):
        with self.lock:
            return self._reserve("live", model, tokens, False, budget)

    def reconcile(self, entries, actual, budget=None):
        if not entries or actual is None:
            return
        with self.lock:
            difference = actual - sum(entry.tokens for entry in entries)
            for entry in entries:
                entry.tokens = 0
            entries[-1].tokens = actual
            if budget is not None:
                budget.used += difference

    def record_rest(self, model, meta, estimate, visual, latency):
        with self.lock:
            ledger = self.rest_usage[model]
            ledger.turns += 1
            ledger.latency_ms = latency
            actual = ledger.receipt(meta)
            if "total" not in actual:
                ledger.estimated += estimate
            if "image" not in actual and "video" not in actual:
                ledger.estimated_visual += visual
            return actual.get("total")

    def rest_snapshot(self):
        with self.lock:
            return {model: ledger.snapshot(self.pricing.get(model, {})) for model, ledger in self.rest_usage.items()}

    def provider_failure(self, channel, model, quota=False):
        with self.lock:
            lane = self.lanes[channel, model]
            lane.failures += 1
            lane.denials += int(quota)
            if quota or lane.failures >= 3:
                lane.blocked_until = self.clock() + 30

    def success(self, channel, model):
        with self.lock:
            self.lanes[channel, model].failures = 0

    def status(self, channel, model):
        with self.lock:
            lane = self.lanes[channel, model]
            return ("cooldown" if self.clock() < lane.blocked_until else "ready", lane.denials)


def provider_quota(error):
    status = str(getattr(error, "status", "")).upper()
    return (getattr(error, "code", None) == 429 or status == "RESOURCE_EXHAUSTED"
            or "RESOURCE_EXHAUSTED" in str(error).upper() or getattr(error, "code", None) == 1013)
