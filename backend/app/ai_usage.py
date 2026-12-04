"""Usage receipts and estimated reservations for Gemini."""

from dataclasses import dataclass, field
from math import ceil


def usage(metadata):
    if metadata is None:
        return {}
    result = {}
    for key, fields in {
        "input": ("prompt_token_count",),
        "output": ("response_token_count", "candidates_token_count"),
        "total": ("total_token_count",),
        "thoughts": ("thoughts_token_count",),
    }.items():
        for name in fields:
            if (value := getattr(metadata, name, None)) is not None:
                result[key] = int(value)
                break
    for name in ("prompt_tokens_details", "response_tokens_details", "candidates_tokens_details"):
        for part in getattr(metadata, name, None) or ():
            modality = str(part.modality or "").split(".")[-1].lower()
            if modality in {"video", "audio", "image"} and part.token_count is not None:
                result[modality] = result.get(modality, 0) + part.token_count
    if "total" not in result and "input" in result and "output" in result:
        result["total"] = result["input"] + result["output"] + result.get("thoughts", 0)
    return result


@dataclass
class UsageLedger:
    actual: dict = field(default_factory=dict)
    estimated: int = 0
    estimated_visual: int = 0
    requests: int = 0
    turns: int = 0
    latency_ms: int | None = None
    previous: dict = field(default_factory=dict)

    def receipt(self, metadata, cumulative=False):
        """Call once per completed turn or REST response, never per audio chunk."""
        current = usage(metadata)
        if cumulative:
            delta = {key: max(0, value - self.previous.get(key, 0)) for key, value in current.items()}
            self.previous.update({key: max(value, self.previous.get(key, 0)) for key, value in current.items()})
            current = delta
        for key, value in current.items():
            self.actual[key] = self.actual.get(key, 0) + value
        return current

    def snapshot(self, pricing):
        actual = self.actual.copy()
        cost = None
        if {"input", "output"} <= pricing.keys() and (actual or self.estimated):
            cost = ((actual.get("input", 0) + self.estimated) * pricing["input"] +
                    (actual.get("output", 0) + actual.get("thoughts", 0)) * pricing["output"]) / 1_000_000
        return {"actual": actual, "estimated": self.estimated, "estimated_visual": self.estimated_visual,
                "requests": self.requests, "turns": self.turns, "latency_ms": self.latency_ms, "cost": cost}


def estimate_rest(contents, schema):
    visual = sum(1024 for part in contents if not isinstance(part, str))
    text = sum(ceil(len(part) / 4) for part in [str(schema), *contents] if isinstance(part, str))
    return text + visual, visual
