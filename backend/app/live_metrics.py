"""Session telemetry for the existing coaching socket."""

from collections import deque
from time import monotonic

from .ai_usage import UsageLedger
from .live_sampling import FrameSampler


class LiveMetrics:
    def __init__(self, coach, budget, fixed=False):
        self.coach = coach
        self.budget = budget
        self.ledger = UsageLedger()
        self.fixed = FrameSampler(coach.sampling, fixed=True)
        self.adaptive = FrameSampler(coach.sampling)
        self.mode = "fixed" if fixed else "adaptive"
        self.transmitted = 0
        self.captured = 0
        self.last_sequence = 0
        self.comparison = {"fixed": 0, "adaptive": 0}
        self.sent_at = deque()
        self.connected = False

    def observe(self, frame, now):
        if not self.last_sequence:
            self.last_sequence = frame.sequence - 1
        self.captured += max(0, frame.sequence - self.last_sequence)
        self.last_sequence = frame.sequence
        for mode, sampler in (("fixed", self.fixed), ("adaptive", self.adaptive)):
            if sampler.ready(frame, now):
                sampler.sent(frame, now)
                self.comparison[mode] += 1

    def snapshot(self, operating, reason=None):
        while self.sent_at and self.sent_at[0] < monotonic() - 5:
            self.sent_at.popleft()
        governor = self.coach.resources
        limiter, events = governor.status("live", self.coach.model)
        baseline = self.comparison["fixed"]
        return {
            "type": "resources", "mode": self.mode, "operating": operating, "reason": reason,
            "fps": len(self.sent_at) / 5 if operating == "cloud" else 0,
            "captured": self.captured, "transmitted": self.transmitted,
            "skipped": self.captured - self.transmitted,
            "baseline": baseline, "adaptive": self.comparison["adaptive"],
            "reduction": 100 * (baseline - self.comparison["adaptive"]) / baseline if baseline else None,
            "budget": self.budget.limit or None, "used": self.budget.used,
            "limiter": "limited" if reason and limiter == "ready" else limiter, "rate_events": events,
            "usage": self.ledger.snapshot(governor.pricing.get(self.coach.model, {})),
            "rest": governor.rest_snapshot(),
        }
