from datetime import timedelta
from pathlib import Path

from ..contracts.game import Contract, Count, Identifier, SlotKind, Version, VillageState
from ..contracts.runs import (
    DeferredUpgrade, ScheduledUpgrade, UpgradePlan, ValidationIssue, ValidationResult, VillageProposal,
)

HORIZON = timedelta(hours=24)
WAR_ISSUE = "WAR_HERO_UNAVAILABLE"


class FixtureUpgrade(Contract):
    target_id: Identifier
    from_level: Version
    slot_kind: SlotKind
    duration_seconds: Version
    cost: dict[Identifier, Count]
    hero: bool = False


class VillageFixtureCatalog(Contract):
    version: Identifier
    upgrades: dict[Identifier, FixtureUpgrade]


def load_village_catalog() -> VillageFixtureCatalog:
    path = Path(__file__).with_name("fixtures") / "village-01.json"
    return VillageFixtureCatalog.model_validate_json(path.read_text(encoding="utf-8"))


def schedule_fixture_upgrades(
    village: VillageState, ranked_ids: list[str], catalog: VillageFixtureCatalog,
) -> UpgradePlan:
    balances = village.balances.copy()
    free_at = {slot.id: max(slot.available_at, village.as_of) for slot in village.slots}
    scheduled = []
    deferred = []
    for upgrade_id in dict.fromkeys(ranked_ids):
        upgrade = catalog.upgrades.get(upgrade_id)
        if upgrade is None or upgrade_id not in village.candidate_ids:
            reason = "UNKNOWN_UPGRADE"
        elif village.target_levels.get(upgrade.target_id) != upgrade.from_level:
            reason = "PREREQUISITE_UNMET"
        elif any(amount > balances.get(resource, 0) for resource, amount in upgrade.cost.items()):
            reason = "INSUFFICIENT_RESOURCES"
        else:
            compatible = [slot.id for slot in village.slots if slot.kind == upgrade.slot_kind]
            slot_id = min(compatible, key=lambda key: (free_at[key], key), default=None)
            reason = "NO_COMPATIBLE_SLOT"
            if slot_id is not None:
                start = free_at[slot_id]
                end = start + timedelta(seconds=upgrade.duration_seconds)
                if end <= village.as_of + HORIZON:
                    scheduled.append(ScheduledUpgrade(
                        upgrade_id=upgrade_id, slot_id=slot_id, start=start, end=end, cost=upgrade.cost,
                    ))
                    for resource, amount in upgrade.cost.items():
                        balances[resource] = balances.get(resource, 0) - amount
                    free_at[slot_id] = end
                    continue
                reason = "OUTSIDE_PLANNING_WINDOW"
        deferred.append(DeferredUpgrade(upgrade_id=upgrade_id, reason_code=reason))

    scheduled.sort(key=lambda item: (item.start, item.slot_id, item.upgrade_id))
    return UpgradePlan(scheduled=scheduled, deferred=deferred)


def validate_fixture_schedule(
    proposal: VillageProposal, village: VillageState, catalog: VillageFixtureCatalog,
) -> ValidationResult:
    """Replay a schedule against the starting snapshot and fixture catalog."""
    slots = {slot.id: slot for slot in village.slots}
    occupied_until = {slot.id: slot.available_at for slot in village.slots}
    balances = village.balances.copy()
    seen = set()
    issues = []
    for index, entry in sorted(enumerate(proposal.plan.scheduled), key=lambda pair: pair[1].start):
        path = f"/scheduled/{index}"
        upgrade = catalog.upgrades.get(entry.upgrade_id)
        slot = slots.get(entry.slot_id)
        codes = []
        if upgrade is None or entry.upgrade_id not in village.candidate_ids:
            codes.append("UNKNOWN_UPGRADE")
        else:
            if upgrade.target_id in seen or village.target_levels.get(upgrade.target_id) != upgrade.from_level:
                codes.append("PREREQUISITE_UNMET")
            if slot is None or slot.kind != upgrade.slot_kind or entry.start < occupied_until[entry.slot_id]:
                codes.append("SLOT_UNAVAILABLE")
            if entry.start < village.as_of or entry.end > village.as_of + HORIZON:
                codes.append("OUTSIDE_PLANNING_WINDOW")
            if entry.cost != upgrade.cost or entry.end - entry.start != timedelta(seconds=upgrade.duration_seconds):
                codes.append("CATALOG_MISMATCH")
            if any(amount > balances.get(resource, 0) for resource, amount in upgrade.cost.items()):
                codes.append("INSUFFICIENT_RESOURCES")
            if upgrade.hero and upgrade.target_id in village.required_hero_ids:
                war = village.war_window
                if village.war_status == "unknown":
                    codes.append("UNKNOWN_WAR_WINDOW")
                elif war is not None and entry.start < war.end and entry.end > war.start:
                    codes.append(WAR_ISSUE)
            seen.add(upgrade.target_id)
            if slot is not None:
                occupied_until[slot.id] = max(occupied_until[slot.id], entry.end)
            for resource, amount in upgrade.cost.items():
                balances[resource] = balances.get(resource, 0) - amount

        issues.extend(ValidationIssue(
            code=code, severity="error", path=path,
            message=f"{entry.upgrade_id}: {code.replace('_', ' ').lower()}.",
        ) for code in codes)

    if {entry.upgrade_id for entry in proposal.plan.scheduled} & {
        entry.upgrade_id for entry in proposal.plan.deferred
    }:
        issues.append(ValidationIssue(
            code="UPGRADE_BOTH_SCHEDULED_AND_DEFERRED", severity="error", path="/deferred",
            message="An upgrade cannot be scheduled and deferred in the same plan.",
        ))
    return ValidationResult(proposal_id=proposal.id, input_version=village.version, passed=not issues, issues=issues)
