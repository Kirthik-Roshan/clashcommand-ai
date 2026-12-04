from datetime import datetime, timezone
from threading import Lock
from time import perf_counter
from uuid import uuid4

from pydantic import Field

from ..contracts.game import BattleActor, BattleEvent, BattleState, Contract, Identifier, UseAbilityAction, Version
from .catalog import FIXTURE_DATA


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


class SimulationView(Contract):
    scenario_id: Identifier
    state: BattleState
    finished: bool = False
    events: list[BattleEvent] = Field(default_factory=list)
    actions: list[UseAbilityAction] = Field(default_factory=list)
    decision_ms: float | None = None


class StaleSimulation(ValueError):
    def __init__(self, current_version: int):
        self.current_version = current_version


class SimulationFinished(ValueError):
    pass


def load_fixture_simulation() -> SimulationScenario:
    path = FIXTURE_DATA / "low-hero-health.json"
    return SimulationScenario.model_validate_json(path.read_text(encoding="utf-8"))


def _choose_ability(
    state: BattleState, event: BattleEvent, scenario: SimulationScenario,
) -> UseAbilityAction | None:
    if (
        event.source != "simulation" or event.kind != "hero_hp_low" or event.battle_id != state.id
        or event.state_version != state.version or event.actor_id != scenario.hero_id
    ):
        return None
    hero = state.actors[scenario.hero_id]
    if not hero.ability_available or state.remaining_seconds == 0 or not 0 < hero.hp == event.value <= scenario.ability_threshold:
        return None
    return UseAbilityAction(
        kind="use_ability", actor_id=scenario.hero_id, trigger_event_id=event.id,
        expected_version=state.version, policy_id="demo-low-health", idempotency_key=f"{event.id}:use_ability",
    )


def _advance(state: BattleState, scenario: SimulationScenario) -> SimulationView:
    hero_id = scenario.hero_id
    hero = state.actors[hero_id]
    hp = max(0, hero.hp - scenario.damage_per_step)
    remaining = max(0, state.remaining_seconds - scenario.step_seconds)
    next_state = state.model_copy(update={
        "tick": state.tick + 1, "version": state.version + 1, "remaining_seconds": remaining,
        "actors": {hero_id: BattleActor(hp=hp, ability_available=hero.ability_available)},
    })
    event_fields = {
        "battle_id": state.id, "state_version": next_state.version, "at": datetime.now(timezone.utc),
        "source": "simulation",
    }
    events = [BattleEvent(id=f"{state.id}:{next_state.version}:timer", kind="timer_changed",
                          value=remaining, **event_fields)]
    actions = []
    decision_ms = None
    if hero.hp > scenario.ability_threshold >= hp > 0:
        low_hp = BattleEvent(id=f"{state.id}:{next_state.version}:low-hp", kind="hero_hp_low",
                             actor_id=hero_id, value=hp, **event_fields)
        events.append(low_hp)
        start = perf_counter()
        action = _choose_ability(next_state, low_hp, scenario)
        decision_ms = (perf_counter() - start) * 1000
        if action is not None:
            hp = min(scenario.starting_hp, hp + scenario.ability_recovery)
            next_state = next_state.model_copy(update={
                "version": next_state.version + 1,
                "actors": {hero_id: BattleActor(hp=hp, ability_available=False)},
            })
            actions.append(action)

    return SimulationView(scenario_id=scenario.id, state=next_state, events=events, actions=actions,
                          finished=hp == 0 or remaining == 0, decision_ms=decision_ms)


class SimulationStore:
    def __init__(self, scenario: SimulationScenario):
        self._scenario = scenario
        self._runs: dict[str, SimulationView] = {}
        self._lock = Lock()

    def create(self) -> SimulationView:
        scenario = self._scenario
        state = BattleState(
            id=uuid4().hex, version=1, tick=0, remaining_seconds=scenario.duration_seconds,
            actors={scenario.hero_id: BattleActor(hp=scenario.starting_hp, ability_available=True)}, inventory={},
        )
        view = SimulationView(scenario_id=scenario.id, state=state)
        with self._lock:
            self._runs[state.id] = view
        return view

    def get(self, run_id: str) -> SimulationView:
        with self._lock:
            return self._runs[run_id]

    def step(self, run_id: str, expected_version: int) -> SimulationView:
        with self._lock:
            current = self._runs[run_id]
            if current.state.version != expected_version:
                raise StaleSimulation(current.state.version)
            if current.finished:
                raise SimulationFinished
            updated = _advance(current.state, self._scenario)
            self._runs[run_id] = updated
            return updated
