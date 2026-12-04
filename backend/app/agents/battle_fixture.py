from ..contracts.game import BuildingObservation, Contract, PlayerProfile
from ..contracts.runs import AttackPlan, ValidationResult
from ..game.catalog import BattleCatalog, FIXTURE_DATA, load_fixture_battle_catalog

BATTLE_FIXTURE_ID = "battle-01"


class BattleScenario(Contract):
    observations: list[BuildingObservation]
    initial_plan: AttackPlan


class BattleFixture(BattleScenario):
    catalog: BattleCatalog


def load_battle_fixture() -> BattleFixture:
    path = FIXTURE_DATA / f"{BATTLE_FIXTURE_ID}.json"
    scenario = BattleScenario.model_validate_json(path.read_text(encoding="utf-8"))
    return BattleFixture(
        observations=scenario.observations, initial_plan=scenario.initial_plan, catalog=load_fixture_battle_catalog(),
    )


def revise_fixture_plan(
    plan: AttackPlan, rejection: ValidationResult, profile: PlayerProfile, catalog: BattleCatalog,
) -> AttackPlan | None:
    errors = {issue.code for issue in rejection.issues if issue.severity == "error"}
    if errors != {"ARMY_CAPACITY_EXCEEDED"}:
        return None

    army = {}
    remaining_slots = profile.troop_capacity
    for troop_id, count in plan.army.items():
        cost = catalog.troop_slots.get(troop_id)
        if cost is None:
            return None
        allowed = min(count, remaining_slots // cost)
        if allowed:
            army[troop_id] = allowed
            remaining_slots -= cost * allowed
    if not army:
        return None
    return plan.model_copy(update={"army": army})
