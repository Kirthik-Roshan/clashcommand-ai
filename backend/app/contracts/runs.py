from typing import Annotated, Literal, Self

from pydantic import Field, JsonValue, StringConstraints, model_validator

from .game import (
    AbilityPolicy,
    BuildingObservation,
    Contract,
    Count,
    Identifier,
    Point,
    SnapshotRef,
    TimeWindow,
    TownHallLevel,
    UtcTimestamp,
    Version,
)

RunKind = Literal["battle", "village"]
RunMode = Literal["fixture", "gemini", "manual"]
TerminalStatus = Literal["approved", "rejected", "needs_input", "failed"]
RunStatus = Literal["queued", "running"] | TerminalStatus
Stage = Literal["runner", "scout", "tactician", "critic", "economy", "reviewer", "simulation"]
Attempt = Annotated[int, Field(strict=True, ge=1, le=3)]


class Callout(Contract):
    kind: Literal["threat", "funnel", "deploy", "spell", "contingency"]
    text: Identifier
    evidence_ids: list[Identifier]
    position: Point | None = None


UnitName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=45,
                                            pattern=r"^[A-Za-z0-9][A-Za-z0-9 .'-]*$")]
OrderCount = Annotated[int, Field(strict=True, ge=1, le=350)]
OrderText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ArmyCapacity(Contract):
    enemy_town_hall: TownHallLevel | None = None
    planning_town_hall: TownHallLevel | None = None
    max_troop_housing: Count | None = None
    source: Literal["player", "enemy", "reference", "unknown"] = "unknown"


class BattleInventory(Contract):
    player_town_hall: TownHallLevel | None = None
    troops: dict[UnitName, OrderCount] = Field(default_factory=dict, max_length=20)
    spells: dict[UnitName, OrderCount] = Field(default_factory=dict, max_length=12)


AttackPhase = Literal["funnel", "entry", "core", "cleanup"]
ATTACK_PHASES: tuple[AttackPhase, ...] = ("funnel", "entry", "core", "cleanup")


class StrategyBrief(Contract):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    approach: OrderText
    tradeoff: OrderText
    fallback: OrderText


class TacticalOrder(Contract):
    kind: Literal["deploy", "spell"]
    phase: AttackPhase | None = None
    position: Point
    after_seconds: Annotated[int, Field(strict=True, ge=0, le=180)] | None = None
    cue: OrderText
    unit: UnitName | None = None
    quantity: OrderCount | None = None

    @model_validator(mode="after")
    def paired_quantity(self) -> Self:
        if (self.unit is None) != (self.quantity is None):
            raise ValueError("A named unit or spell requires a quantity.")
        return self


class AttackPlan(Contract):
    army: dict[Identifier, Version]
    spells: dict[Identifier, Version]
    hero_ids: list[Identifier]
    entry: Point
    callouts: list[Callout]
    orders: list[TacticalOrder] = Field(default_factory=list, max_length=12)
    strategy: StrategyBrief | None = None
    troop_housing_used: Count | None = None


class ScheduledUpgrade(TimeWindow):
    upgrade_id: Identifier
    slot_id: Identifier
    cost: dict[Identifier, Count]


class DeferredUpgrade(Contract):
    upgrade_id: Identifier
    reason_code: Identifier


class UpgradePlan(Contract):
    scheduled: list[ScheduledUpgrade]
    deferred: list[DeferredUpgrade]


class ProposalBase(Contract):
    id: Identifier
    run_id: Identifier
    attempt: Attempt
    input_version: Version
    created_at: UtcTimestamp


class BattleProposal(ProposalBase):
    kind: Literal["battle"]
    plan: AttackPlan


class VillageProposal(ProposalBase):
    kind: Literal["village"]
    plan: UpgradePlan


AgentProposal = Annotated[BattleProposal | VillageProposal, Field(discriminator="kind")]


class ValidationIssue(Contract):
    code: Identifier
    severity: Literal["error", "warning"]
    path: str
    message: Identifier


class ValidationResult(Contract):
    proposal_id: Identifier
    input_version: Version
    passed: bool
    issues: list[ValidationIssue]

    @model_validator(mode="after")
    def agrees_with_issues(self) -> Self:
        if self.passed == any(issue.severity == "error" for issue in self.issues):
            raise ValueError("passed must reflect the presence of hard errors")
        return self


class RunRequestBase(Contract):
    schema_version: Literal[1] = 1
    mode: RunMode


class BattleRunRequest(RunRequestBase):
    mode: Literal["fixture", "gemini"]
    kind: Literal["battle"]
    profile: SnapshotRef
    fixture_id: Identifier | None = None
    strategy: Literal["local", "gemini", "advisory"] = "local"
    inventory: BattleInventory | None = None

    @model_validator(mode="after")
    def correct_fixture_mode(self) -> Self:
        if (self.mode == "fixture") != (self.fixture_id is not None):
            raise ValueError("fixture_id is required exactly in fixture mode")
        if self.mode == "fixture" and self.strategy != "local":
            raise ValueError("Gemini strategy requires Gemini screenshot mode")
        if self.inventory is not None and self.strategy != "advisory":
            raise ValueError("A declared inventory is supported with advisory planning.")
        return self


class VillageRunRequest(RunRequestBase):
    kind: Literal["village"]
    village: SnapshotRef


RunRequest = Annotated[BattleRunRequest | VillageRunRequest, Field(discriminator="kind")]


class RunInput(SnapshotRef):
    catalog_version: Identifier


class BattleResult(Contract):
    kind: Literal["battle"]
    proposal_id: Identifier
    observations: list[BuildingObservation]
    plan: AttackPlan
    alternate_entry: Point | None = None
    alternatives: list[AttackPlan] = Field(default_factory=list, max_length=2)
    army_capacity: ArmyCapacity | None = None
    contingency: AbilityPolicy | None = None
    advisory: bool = False


class VillageResult(Contract):
    kind: Literal["village"]
    proposal_id: Identifier
    plan: UpgradePlan


RunResult = Annotated[BattleResult | VillageResult, Field(discriminator="kind")]


class RunError(Contract):
    code: Identifier
    message: Identifier


class RunCreated(Contract):
    run_id: Identifier
    status: Literal["queued"] = "queued"


class RunView(Contract):
    run_id: Identifier
    kind: RunKind
    mode: RunMode
    status: RunStatus
    input: RunInput
    result: RunResult | None = None
    error: RunError | None = None

    @model_validator(mode="after")
    def consistent_outcome(self) -> Self:
        if (self.result is not None) != (self.status == "approved"):
            raise ValueError("a result is required exactly for an approved run")
        if self.result is not None and self.result.kind != self.kind:
            raise ValueError("result kind must match the run")
        if (self.error is not None) != (self.status in {"rejected", "needs_input", "failed"}):
            raise ValueError("an error is required for an unsuccessful terminal run")
        return self


class EventDetails(Contract):
    stage: Stage
    kind: Literal[
        "run_queued", "run_started", "run_finished", "observations_recorded",
        "proposal_created", "tool_completed", "validation_completed", "revision_requested",
    ]
    attempt: Attempt | None = None
    duration_ms: Annotated[float, Field(ge=0, allow_inf_nan=False)] | None = None
    data: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_event_payload(self) -> Self:
        if self.kind == "validation_completed":
            ValidationResult.model_validate(self.data)
        return self


class AgentEvent(EventDetails):
    run_id: Identifier
    seq: Version
    at: UtcTimestamp


class EventsPage(Contract):
    events: list[AgentEvent]
    next_after: Count


class RunDashboard(Contract):
    run: RunView
    panel_events: list[AgentEvent]
    activity: EventsPage
