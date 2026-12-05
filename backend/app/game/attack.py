from collections import Counter
from typing import Literal

from ..contracts.game import BuildingObservation, PlayerProfile
from ..contracts.runs import ATTACK_PHASES, BattleInventory, BattleProposal, ValidationIssue, ValidationResult
from .army_capacity import housing_used, resolve_capacity, troop_spaces
from .catalog import BattleCatalog, MIN_VISIBLE_CONFIDENCE


def is_visible(observation: BuildingObservation) -> bool:
    return (
        observation.building_id is not None
        and observation.position is not None
        and observation.confidence >= MIN_VISIBLE_CONFIDENCE
    )


def _check_loadout(
    kind: Literal["troop", "spell"],
    quantities: dict[str, int],
    levels: dict[str, int],
    slot_costs: dict[str, int | None],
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
                message=f"The catalog has no slot cost for {item_id}.",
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


def validate_attack(
    proposal: BattleProposal,
    profile: PlayerProfile,
    observations: list[BuildingObservation],
    catalog: BattleCatalog,
    inventory: BattleInventory | None = None,
    require_full_plan: bool = False,
) -> ValidationResult:
    """Check an attack against the pinned capabilities, slot costs, and visible evidence."""
    plan = proposal.plan
    issues = _check_fixture_loadout(proposal, profile, catalog) if inventory is None else _check_orders(proposal, inventory, observations)
    if require_full_plan:
        phases = list(dict.fromkeys(order.phase for order in plan.orders if order.kind == "deploy"))
        order_phases = [ATTACK_PHASES.index(order.phase) for order in plan.orders if order.phase is not None]
        timings = [order.after_seconds for order in plan.orders if order.after_seconds is not None]
        if (plan.strategy is None or phases != list(ATTACK_PHASES) or len(order_phases) != len(plan.orders)
                or order_phases != sorted(order_phases) or timings != sorted(timings)):
            issues.append(ValidationIssue(code="INCOMPLETE_ATTACK_SEQUENCE", severity="error", path="/orders",
                                          message="Provide ordered funnel, entry, core push and cleanup deployment steps."))
    if proposal.input_version != profile.version:
        issues.append(ValidationIssue(
            code="STALE_SNAPSHOT", severity="error", path="/input_version",
            message="The proposal targets a different player snapshot version.",
        ))

    visible_ids = {observation.id for observation in observations if is_visible(observation)}
    for index, callout in enumerate(plan.callouts):
        if set(callout.evidence_ids) - visible_ids or (callout.kind == "threat" and not callout.evidence_ids):
            issues.append(ValidationIssue(
                code="UNSUPPORTED_CALLOUT", severity="error", path=f"/callouts/{index}/evidence_ids",
                message="Cite visible observations for claims about the enemy base.",
            ))

    return ValidationResult(
        proposal_id=proposal.id, input_version=profile.version, passed=not issues, issues=issues,
    )


def _check_fixture_loadout(proposal: BattleProposal, profile: PlayerProfile, catalog: BattleCatalog) -> list[ValidationIssue]:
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
    return issues


def _check_orders(proposal: BattleProposal, inventory: BattleInventory,
                  observations: list[BuildingObservation]) -> list[ValidationIssue]:
    plan = proposal.plan
    issues = []
    if not any(order.kind == "deploy" for order in plan.orders):
        issues.append(ValidationIssue(
            code="DEPLOYMENT_REQUIRED", severity="error", path="/orders", message="Suggest a troop deployment point.",
        ))
    capacity = resolve_capacity(inventory, observations)
    suggest_army = not inventory.troops and capacity.max_troop_housing is not None
    for kind, allowed, summary in (("deploy", inventory.troops, plan.army), ("spell", inventory.spells, plan.spells)):
        counts: Counter[str] = Counter()
        for order in plan.orders:
            if order.kind == kind and order.unit is not None and order.quantity is not None:
                counts[order.unit] += order.quantity
        if kind == "deploy" and suggest_army:
            housing = housing_used(dict(counts), troop_spaces(capacity.planning_town_hall))
            if (counts != summary or housing is None or housing > capacity.max_troop_housing
                    or any(order.unit is None for order in plan.orders if order.kind == "deploy")):
                issues.append(ValidationIssue(code="INVALID_ARMY_COMPOSITION", severity="error", path="/orders",
                                              message="Name each troop and keep its summed housing within the Town Hall limit."))
            continue
        if counts != summary or any(amount > allowed.get(unit, 0) for unit, amount in counts.items()):
            issues.append(ValidationIssue(
                code="INVENTORY_MISMATCH", severity="error", path="/orders",
                message=f"{kind.title()} orders must stay within the player-declared counts.",
            ))
    return issues
