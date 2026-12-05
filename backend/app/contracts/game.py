from datetime import datetime, timezone
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)


def as_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc)


Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
UtcTimestamp = Annotated[AwareDatetime, AfterValidator(as_utc)]
Version = Annotated[int, Field(strict=True, ge=1)]
Count = Annotated[int, Field(strict=True, ge=0)]
Confidence = Annotated[float, Field(ge=0, le=1)]
Source = Literal["fixture", "manual", "model", "simulation", "replay", "detected"]
SlotKind = Literal["builder", "lab"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SnapshotRef(Contract):
    id: Identifier
    version: Version


class Snapshot(SnapshotRef):
    source: Literal["fixture", "manual"]
    as_of: UtcTimestamp


class PlayerProfile(Snapshot):
    troop_capacity: Count
    spell_capacity: Count
    troop_levels: dict[Identifier, Version]
    spell_levels: dict[Identifier, Version]
    available_hero_ids: list[Identifier]


class Slot(Contract):
    id: Identifier
    kind: SlotKind
    available_at: UtcTimestamp


class TimeWindow(Contract):
    start: UtcTimestamp
    end: UtcTimestamp

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class VillageState(Snapshot):
    balances: dict[Identifier, Count]
    slots: list[Slot]
    target_levels: dict[Identifier, Version]
    candidate_ids: list[Identifier]
    required_hero_ids: list[Identifier]
    war_status: Literal["unknown", "none", "scheduled"]
    war_window: TimeWindow | None = None
    cwl_windows: list[TimeWindow] = Field(default_factory=list)
    upgrade_names: dict[Identifier, Identifier] = Field(default_factory=dict)

    @model_validator(mode="after")
    def consistent_war_status(self) -> Self:
        if (self.war_status == "scheduled") != (self.war_window is not None):
            raise ValueError("a war window is required exactly when war is scheduled")
        if len({slot.id for slot in self.slots}) != len(self.slots):
            raise ValueError("slot IDs must be unique")
        return self


class Point(Contract):
    x: Confidence
    y: Confidence


TownHallLevel = Annotated[int, Field(strict=True, ge=1, le=19)]


class BuildingObservation(Contract):
    town_hall_level: TownHallLevel | None = None
    id: Identifier
    building_id: Identifier | None
    position: Point | None
    confidence: Confidence
    source: Source
    observed_at: UtcTimestamp


class BattleActor(Contract):
    hp: Count
    ability_available: bool


class BattleState(SnapshotRef):
    source: Literal["simulation"] = "simulation"
    tick: Count
    remaining_seconds: Count
    actors: dict[Identifier, BattleActor]
    inventory: dict[Identifier, Count]


class BattleEvent(Contract):
    id: Identifier
    battle_id: Identifier
    state_version: Version
    source: Literal["simulation", "replay", "detected"]
    at: UtcTimestamp
    kind: Literal["hero_hp_low", "timer_changed", "trap_triggered", "spell_cast"]
    actor_id: Identifier | None = None
    value: Count
    confidence: Confidence | None = None


class AbilityPolicy(Contract):
    id: Literal["demo-low-health"] = "demo-low-health"
    trigger: Literal["hero_hp_low"] = "hero_hp_low"
    action: Literal["use_ability"] = "use_ability"
    source: Literal["simulation"] = "simulation"
    actor_id: Identifier
    hp_threshold: Version
    minimum_confidence: Literal[1.0] = 1.0
    requires_current_version: Literal[True] = True


class ActionBase(Contract):
    idempotency_key: Identifier
    policy_id: Identifier
    trigger_event_id: Identifier
    expected_version: Version


class DeployAction(ActionBase):
    kind: Literal["deploy"]
    troop_id: Identifier
    quantity: Version
    position: Point


class UseAbilityAction(ActionBase):
    kind: Literal["use_ability"]
    actor_id: Identifier


class WaitAction(ActionBase):
    kind: Literal["wait"]


AgentAction = Annotated[DeployAction | UseAbilityAction | WaitAction, Field(discriminator="kind")]
