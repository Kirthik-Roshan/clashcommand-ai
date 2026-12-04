"""Local battle records and compact evidence-based planning history."""

from collections import defaultdict
from datetime import datetime, timezone
from typing import Annotated, Literal

from pydantic import Field, JsonValue, StringConstraints

from .contracts.game import Contract, Identifier
from .game.recovery import RecoveryView

BattleSource = Literal["live", "replay", "simulation"]
FEEDBACK = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
PATTERNS = {
    "critical_hero_health": "Prepare an ability contingency and verify hero health before committing support.",
    "early_spell_expenditure": "State the spell hold cue explicitly and plan a route that works if the spell is spent.",
}


class BattleFeedback(Contract):
    note: FEEDBACK


class ReplayReview(Contract):
    run_id: Identifier | None = None
    outcome: Literal["Victory", "Defeat", "Draw"] | None = None
    synthetic: bool = False


class BattleExperience(Contract):
    id: Identifier
    profile_id: Identifier
    source: BattleSource
    observation_source: str
    synthetic: bool = False
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    recovery: RecoveryView
    outcome: str | None = None
    feedback: str | None = None
    usage: dict[str, JsonValue] = Field(default_factory=dict)
    latency_ms: float | None = None
    state_version: int = 0


def experience_patterns(records: list[BattleExperience], minimum: int = 2) -> list[dict]:
    battles = defaultdict(set)
    for record in records:
        for item in record.recovery.timeline:
            if item.kind in PATTERNS and item.evidence_id:
                battles[item.kind].add(record.id)
    ranked = sorted(battles.items(), key=lambda item: (-len(item[1]), item[0]))
    return [{"kind": kind, "battles": len(ids), "recommendation": PATTERNS[kind]}
            for kind, ids in ranked if len(ids) >= minimum][:3]
