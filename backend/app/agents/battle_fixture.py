from pathlib import Path
from typing import Literal

from ..contracts.game import BuildingObservation, Contract, Identifier, PlayerProfile, Version
from ..contracts.runs import AttackPlan, BattleProposal, ValidationIssue, ValidationResult

BATTLE_FIXTURE_ID = "battle-01"


class FixtureCatalog(Contract):
    version: Identifier
    troop_slots: dict[Identifier, Version]
    spell_slots: dict[Identifier, Version]


class BattleFixture(Contract):
    catalog: FixtureCatalog
    observations: list[BuildingObservation]
    initial_plan: AttackPlan


def load_battle_fixture() -> BattleFixture:
    path = Path(__file__).with_name("fixtures") / f"{BATTLE_FIXTURE_ID}.json"
    return BattleFixture.model_validate_json(path.read_text(encoding="utf-8"))


def _check_loadout(
    kind: Literal["troop", "spell"],
    quantities: dict[str, int],
    levels: dict[str, int],
    slot_costs: dict[str, int],
    capacity: int,
) -> list[ValidationIssue]:
    issues = []
    path = "/army" if kind == "troop" else "/spells"
    used_slots = 0
    for item_id, quantity in quantities.items():
        if item_id not in levels:
            issues.append(ValidationIssue(
                code=f"{kind.upper()}_UNAVAILABLE", severity="error", path=path,
                message=f"{item_id} is unavailable in the player snapshot.",
            ))
        cost = slot_costs.get(item_id)
        if cost is None:
            issues.append(ValidationIssue(
                code="UNKNOWN_SLOT_COST", severity="error", path=path,
                message=f"The fixture has no slot cost for {item_id}.",
            ))
        else:
            used_slots += cost * quantity

    if used_slots > capacity:
        code = "ARMY_CAPACITY_EXCEEDED" if kind == "troop" else "SPELL_CAPACITY_EXCEEDED"
        issues.append(ValidationIssue(
            code=code, severity="error", path=path,
            message=f"{used_slots} slots requested. The player snapshot allows {capacity}.",
        ))
    return issues


def validate_fixture_attack(
    proposal: BattleProposal,
    profile: PlayerProfile,
    observations: list[BuildingObservation],
    catalog: FixtureCatalog,
) -> ValidationResult:
    """Validate synthetic battle inputs while the game-tools validator is developed."""
    plan = proposal.plan
    issues = _check_loadout("troop", plan.army, profile.troop_levels, catalog.troop_slots, profile.troop_capacity)
    issues.extend(_check_loadout("spell", plan.spells, profile.spell_levels, catalog.spell_slots, profile.spell_capacity))
    if not plan.army:
        issues.append(ValidationIssue(
            code="ARMY_REQUIRED", severity="error", path="/army", message="Deploy at least one troop.",
        ))
    if len(set(plan.hero_ids)) != len(plan.hero_ids) or set(plan.hero_ids) - set(profile.available_hero_ids):
        issues.append(ValidationIssue(
            code="INVALID_HERO_SELECTION", severity="error", path="/hero_ids",
            message="Select available heroes at most once.",
        ))

    visible_ids = {observation.id for observation in observations if observation.building_id is not None}
    for index, callout in enumerate(plan.callouts):
        if set(callout.evidence_ids) - visible_ids or (callout.kind == "threat" and not callout.evidence_ids):
            issues.append(ValidationIssue(
                code="UNSUPPORTED_CALLOUT", severity="error", path=f"/callouts/{index}/evidence_ids",
                message="Cite visible observations for claims about the enemy base.",
            ))

    return ValidationResult(
        proposal_id=proposal.id, input_version=profile.version, passed=not issues, issues=issues,
    )


def revise_fixture_plan(
    plan: AttackPlan, rejection: ValidationResult, profile: PlayerProfile, catalog: FixtureCatalog,
) -> AttackPlan | None:
    errors = {issue.code for issue in rejection.issues if issue.severity == "error"}
    if errors != {"ARMY_CAPACITY_EXCEEDED"}:
        return None

    army = {}
    remaining_slots = profile.troop_capacity
    for troop_id, count in plan.army.items():
        cost = catalog.troop_slots[troop_id]
        allowed = min(count, remaining_slots // cost)
        if allowed:
            army[troop_id] = allowed
            remaining_slots -= cost * allowed
    if not army:
        return None
    return plan.model_copy(update={"army": army})
