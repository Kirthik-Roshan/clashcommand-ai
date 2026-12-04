from typing import Literal
from datetime import datetime, timezone
from threading import Lock
from time import perf_counter
from uuid import uuid4

from pydantic import Field

from ..contracts.runs import AttackPlan
from ..contracts.game import AbilityPolicy, BattleActor, BattleEvent, BattleState, Contract, Count, Identifier, Point, UseAbilityAction, Version
from .catalog import FIXTURE_DATA
from .reaction import AbilityDecision, evaluate_ability
from .recovery import RecoveryCritic, RecoveryView, checkpoints, recover_simulation


class SimulationScenario(Contract):
    id: Identifier
    source_ref: Identifier
    hero_id: Identifier
    starting_hp: Version
    damage_per_step: Version
    ability_threshold: Version
    ability_recovery: Version
    duration_seconds: Version
    step_seconds: Version


class SimulationStep(Contract):
    expected_version: Version
    auto_decide: bool = True
    inject_damage: bool = False
    cast_spell: bool = False


class FieldUnit(Contract):
    id: Identifier
    role: Literal["hero", "troop", "defense"]
    hp: Count
    position: Point


class SimulationView(Contract):
    scenario_id: Identifier
    state: BattleState
    field: list[FieldUnit] = Field(default_factory=list)
    finished: bool = False
    events: list[BattleEvent] = Field(default_factory=list)
    actions: list[UseAbilityAction] = Field(default_factory=list)
    policy: AbilityPolicy | None = None
    decision: AbilityDecision | None = None
    decision_ms: float | None = None
    recovery: RecoveryView = Field(default_factory=RecoveryView)


class StaleSimulation(ValueError):
    def __init__(self, current_version: int):
        self.current_version = current_version


class SimulationFinished(ValueError):
    pass


class SpellUnavailable(ValueError):
    pass


def load_fixture_simulation() -> SimulationScenario:
    path = FIXTURE_DATA / "low-hero-health.json"
    return SimulationScenario.model_validate_json(path.read_text(encoding="utf-8"))


def _field(state: BattleState, scenario: SimulationScenario, defense_hp: int) -> list[FieldUnit]:
    progress = min(state.tick, 6)
    return [
        FieldUnit(id=scenario.hero_id, role="hero", hp=state.actors[scenario.hero_id].hp,
                  position=Point(x=0.18 + progress * 0.07, y=0.70 - progress * 0.028)),
        FieldUnit(id="demo-troop", role="troop", hp=max(0, 50 - state.tick * 4),
                  position=Point(x=0.32 + progress * 0.056, y=0.61 - progress * 0.032)),
        FieldUnit(id="demo-defense", role="defense", hp=defense_hp, position=Point(x=0.73, y=0.32)),
    ]


def _advance(
    previous: SimulationView, scenario: SimulationScenario, auto_decide: bool, inject_damage: bool, cast_spell: bool,
    validate: RecoveryCritic | None,
) -> SimulationView:
    state = previous.state
    if cast_spell and not state.inventory.get("demo-spell", 0):
        raise SpellUnavailable
    hero_id = scenario.hero_id
    hero = state.actors[hero_id]
    damage = scenario.damage_per_step + (15 if inject_damage else 0)
    hp = max(0, hero.hp - damage)
    remaining = max(0, state.remaining_seconds - scenario.step_seconds)
    next_state = state.model_copy(update={
        "tick": state.tick + 1, "version": state.version + 1, "remaining_seconds": remaining,
        "inventory": {"demo-spell": state.inventory.get("demo-spell", 0) - int(cast_spell)},
        "actors": {hero_id: BattleActor(hp=hp, ability_available=hero.ability_available)},
    })
    event_fields = {
        "battle_id": state.id, "state_version": next_state.version, "at": datetime.now(timezone.utc),
        "source": "simulation",
    }
    events = [BattleEvent(id=f"{state.id}:{next_state.version}:timer", kind="timer_changed",
                          value=remaining, **event_fields)]
    if inject_damage:
        events.append(BattleEvent(id=f"{state.id}:{next_state.version}:trap", kind="trap_triggered",
                                  actor_id=hero_id, value=15, **event_fields))
    if cast_spell:
        events.append(BattleEvent(id=f"{state.id}:{next_state.version}:spell", kind="spell_cast",
                                  value=20, **event_fields))
    actions = []
    decision = None
    reviewed_ability = None
    observed_state = next_state
    decision_ms = None
    policy = previous.policy or AbilityPolicy(actor_id=hero_id, hp_threshold=scenario.ability_threshold)
    threshold = policy.hp_threshold
    if 0 < hp <= threshold and (hero.hp > threshold or hero.ability_available):
        low_hp = BattleEvent(id=f"{state.id}:{next_state.version}:low-hp", kind="hero_hp_low",
                             actor_id=hero_id, value=hp, confidence=1.0, **event_fields)
        events.append(low_hp)
        action = None
        start = perf_counter()
        reviewed_ability = evaluate_ability(next_state, low_hp, policy)
        if auto_decide:
            decision = reviewed_ability
            action = decision.action
            decision_ms = (perf_counter() - start) * 1000
        if action is not None:
            hp = min(scenario.starting_hp, hp + scenario.ability_recovery)
            next_state = next_state.model_copy(update={
                "version": next_state.version + 1,
                "actors": {hero_id: BattleActor(hp=hp, ability_available=False)},
            })
            actions.append(action)

    defense_hp = next(unit.hp for unit in previous.field if unit.role == "defense")
    defense_hp = max(0, defense_hp - (8 if next_state.tick >= 2 and hp > 0 else 0) - (20 if cast_spell else 0))
    finished = hp == 0 or remaining == 0 or defense_hp == 0
    recovery = recover_simulation(previous.recovery, observed_state, events, reviewed_ability, validate, finished)
    return SimulationView(scenario_id=scenario.id, state=next_state, events=events, actions=actions, recovery=recovery,
                          field=_field(next_state, scenario, defense_hp),
                          finished=finished,
                          policy=policy, decision=decision, decision_ms=decision_ms)


class SimulationStore:
    def __init__(self, scenario: SimulationScenario):
        self._scenarios = {
            scenario.id: scenario,
            "sustained-pressure": scenario.model_copy(update={
                "id": "sustained-pressure", "damage_per_step": 15, "duration_seconds": 45,
            }),
        }
        self._default = scenario.id
        self._runs: dict[str, SimulationView] = {}
        self._lock = Lock()
        self._critics: dict[str, RecoveryCritic] = {}

    def create(self, scenario_id: str | None = None, policy: AbilityPolicy | None = None,
               plan: AttackPlan | None = None, validate: RecoveryCritic | None = None) -> SimulationView:
        scenario = self._scenarios[scenario_id or self._default]
        state = BattleState(
            id=uuid4().hex, version=1, tick=0, remaining_seconds=scenario.duration_seconds,
            actors={scenario.hero_id: BattleActor(hp=scenario.starting_hp, ability_available=True)}, inventory={"demo-spell": 1},
        )
        view = SimulationView(scenario_id=scenario.id, state=state, field=_field(state, scenario, 55),
                              recovery=checkpoints(plan, simulation=True),
                              policy=policy or AbilityPolicy(actor_id=scenario.hero_id, hp_threshold=scenario.ability_threshold))
        with self._lock:
            if len(self._runs) >= 128:
                oldest = next(iter(self._runs))
                del self._runs[oldest]
                self._critics.pop(oldest, None)
            if validate is not None:
                self._critics[state.id] = validate
            self._runs[state.id] = view
        return view

    def remove(self, run_id: str) -> None:
        with self._lock:
            self._runs.pop(run_id, None)
            self._critics.pop(run_id, None)

    def get(self, run_id: str) -> SimulationView:
        with self._lock:
            return self._runs[run_id]

    def step(
        self, run_id: str, expected_version: int, auto_decide: bool = True, inject_damage: bool = False,
        cast_spell: bool = False,
    ) -> SimulationView:
        with self._lock:
            current = self._runs[run_id]
            if current.state.version != expected_version:
                raise StaleSimulation(current.state.version)
            if current.finished:
                raise SimulationFinished
            updated = _advance(current, self._scenarios[current.scenario_id], auto_decide, inject_damage, cast_spell,
                               self._critics.get(run_id))
            self._runs[run_id] = updated
            return updated
