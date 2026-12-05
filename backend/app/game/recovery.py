"""Evidence-driven checkpoint tracking for the simulator and verified mobile HUD."""

from collections.abc import Callable
from datetime import datetime
from typing import Literal

from pydantic import Field

from ..contracts.game import BattleEvent, BattleState, Contract
from ..contracts.runs import AttackPlan, ValidationResult
from .reaction import AbilityDecision

CheckpointStatus = Literal["pending", "completed", "failed", "uncertain"]
RecoveryCritic = Callable[[AttackPlan], ValidationResult]
MAX_REVISIONS = 2
REVISION_COOLDOWN = 2  # simulation ticks


class Checkpoint(Contract):
    id: str
    phase: str
    expected: str
    completion: str
    failure: str
    units: list[str] = Field(default_factory=list)
    contingency: str | None = None
    status: CheckpointStatus = "pending"
    observed: str | None = None


class RecoveryEntry(Contract):
    checkpoint: str
    kind: str
    evidence_id: str
    observed: str
    at: datetime
    state_version: int
    recommendation: str | None = None
    validation: str
    revision: int | None = None


class RecoveryView(Contract):
    original: AttackPlan | None = None
    active_plan: AttackPlan | None = None
    checkpoints: list[Checkpoint] = Field(default_factory=list)
    timeline: list[RecoveryEntry] = Field(default_factory=list)
    revisions: int = 0
    last_revision_tick: int | None = None

    @property
    def active_checkpoint(self) -> str | None:
        return next((step.id for step in self.checkpoints if step.status == "pending"), None)


def checkpoints(plan: AttackPlan | None, simulation: bool = False) -> RecoveryView:
    phases = [Checkpoint(id="battle", phase="Start", expected="Battle begins", completion="Verified battle state",
                         failure="No confirmed start")]
    if simulation and plan:
        if plan.hero_ids:
            phases.append(Checkpoint(
                id="hero", phase="Opening", expected="Hero survives the opening above the ability threshold",
                units=plan.hero_ids, completion="Hero remains healthy after the opening",
                failure="Versioned critical health event",
                contingency="Use the hero ability when the reaction policy confirms availability.",
            ))
        if plan.spells.get("demo-spell"):
            phases.append(Checkpoint(
                id="reserve", phase="Before first engagement", expected="Keep one demo spell through tick 1",
                units=["demo-spell"], completion="One spell remains when engagement begins",
                failure="The spell is observed spent during tick 1",
            ))
    elif plan:
        phases.extend(Checkpoint(
            id=f"order-{index}", phase=order.phase.title() if order.phase else (
                f"~{order.after_seconds}s" if order.after_seconds is not None else "On cue"),
            expected=order.cue, units=[order.unit] if order.unit else [],
            completion="Deployment or cast verified", failure="Deviation supported by gameplay evidence",
            status="uncertain",
        ) for index, order in enumerate(plan.orders, 1))
    phases.append(Checkpoint(id="finish", phase="Finish", expected="Battle reaches its end",
                             completion="Verified battle end", failure="End state unavailable"))
    return RecoveryView(original=plan, active_plan=plan, checkpoints=phases)


def update_checkpoint(view: RecoveryView, key: str, status: CheckpointStatus, observed: str) -> None:
    for phase in view.checkpoints:
        if phase.id == key and phase.status in {"pending", "uncertain"}:
            phase.status, phase.observed = status, observed


def observe_hud(view: RecoveryView, screen: str) -> bool:
    before = [step.status for step in view.checkpoints]
    if screen == "BATTLE_ACTIVE":
        update_checkpoint(view, "battle", "completed", "Battle HUD recognized locally.")
    if screen == "BATTLE_COMPLETE":
        update_checkpoint(view, "finish", "completed", "Battle-end HUD recognized. Stars and result remain unknown.")
    return before != [step.status for step in view.checkpoints]


def recover_simulation(
    previous: RecoveryView, state: BattleState, events: list[BattleEvent],
    ability: AbilityDecision | None, validate: RecoveryCritic | None, finished: bool,
) -> RecoveryView:
    view = previous.model_copy(deep=True)
    update_checkpoint(view, "battle", "completed", "Simulation advanced.")
    valid = [event for event in events if event.battle_id == state.id and event.state_version == state.version
             and event.source == "simulation"
             and not any(item.evidence_id == event.id for item in view.timeline)]
    for event in valid:
        if event.kind == "hero_hp_low" and event.confidence == 1 and event.actor_id in state.actors:
            hero = state.actors[event.actor_id]
            if hero.hp != event.value or not any(step.id == "hero" and step.status == "pending" for step in view.checkpoints):
                continue
            observed = f"Hero critical at {event.value}% HP."
            update_checkpoint(view, "hero", "failed", observed)
            accepted = bool(ability and ability.trigger_event_id == event.id and ability.action
                            and ability.action.expected_version == state.version and hero.ability_available)
            view.timeline.append(_entry(event, "hero", "critical_hero_health", observed,
                                        "Use the available hero ability now." if accepted else None,
                                        "Reaction policy passed" if accepted else "No eligible ability"))
        if event.kind == "spell_cast" and state.tick == 1 and state.inventory.get("demo-spell") == 0:
            if any(item.checkpoint == "reserve" for item in view.timeline):
                continue
            if not any(step.id == "reserve" and step.status == "pending" for step in view.checkpoints):
                continue
            observed = "The spell was spent before first engagement. Inventory confirms zero remaining."
            update_checkpoint(view, "reserve", "failed", observed)
            item = _entry(event, "reserve", "early_spell_expenditure", observed, None, "Revision unavailable")
            if (validate and view.active_plan and view.revisions < MAX_REVISIONS and
                    (view.last_revision_tick is None or state.tick - view.last_revision_tick >= REVISION_COOLDOWN)):
                proposal = view.active_plan.model_copy(update={
                    "spells": {name: n for name, n in view.active_plan.spells.items() if state.inventory.get(name, 0) >= n},
                    "orders": [order for order in view.active_plan.orders if order.kind != "spell"],
                    "callouts": [cue for cue in view.active_plan.callouts if cue.kind != "spell"],
                })
                view.last_revision_tick = state.tick
                check = validate(proposal)
                item.validation = "Critic passed" if check.passed else "Critic rejected: " + ", ".join(x.code for x in check.issues)
                if check.passed:
                    view.revisions += 1
                    view.active_plan = proposal
                    item.revision = view.revisions
                    item.recommendation = "Continue the verified troop plan and omit the spent spell."
            view.timeline.append(item)
    if state.tick >= 2:
        if state.inventory.get("demo-spell", 0) > 0 and valid:
            update_checkpoint(view, "reserve", "completed", "Spell inventory remained available at engagement.")
        if valid and not any(event.kind == "hero_hp_low" for event in valid):
            heroes = [state.actors.get(unit) for phase in view.checkpoints if phase.id == "hero" for unit in phase.units]
            if heroes and all(hero is not None and hero.hp > 0 for hero in heroes):
                update_checkpoint(view, "hero", "completed", "Hero survived the opening without a critical-health event.")
    if finished:
        update_checkpoint(view, "finish", "completed", "Simulation reached a terminal state.")
        for phase in view.checkpoints:
            if phase.status == "pending":
                phase.status = "uncertain"
    return view


def _entry(event: BattleEvent, checkpoint: str, kind: str, observed: str,
           recommendation: str | None, validation: str) -> RecoveryEntry:
    return RecoveryEntry(checkpoint=checkpoint, kind=kind, evidence_id=event.id, observed=observed,
                         at=event.at, state_version=event.state_version, recommendation=recommendation,
                         validation=validation)
