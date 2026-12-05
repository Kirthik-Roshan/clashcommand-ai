from datetime import datetime, timedelta
from heapq import heappop, heappush

from ..contracts.game import VillageState
from ..contracts.runs import (
    DeferredUpgrade, ScheduledUpgrade, UpgradePlan, ValidationIssue, ValidationResult, VillageProposal,
)
from .catalog import UpgradeCatalog, UpgradeSpec

HORIZON = timedelta(hours=24)
VILLAGE_HORIZON = timedelta(days=30)
WAR_ISSUE = "WAR_HERO_UNAVAILABLE"
CWL_ISSUE = "CWL_HERO_UNAVAILABLE"


def planning_horizon(village: VillageState) -> timedelta:
    return HORIZON if village.source == "fixture" else VILLAGE_HORIZON


def protected_by_cwl(village: VillageState, start: datetime, end: datetime) -> bool:
    return any(start < window.end and end > window.start for window in village.cwl_windows)


def schedule_upgrades(village: VillageState, ranked_ids: list[str], catalog: UpgradeCatalog) -> UpgradePlan:
    """Allocate a candidate schedule for independent war and constraint review."""
    balances = village.balances.copy()
    free_at = {slot.id: max(slot.available_at, village.as_of) for slot in village.slots}
    levels = village.target_levels.copy()
    # Keep completion times by level so a lower prerequisite can be satisfied by an earlier upgrade.
    completions: dict[str, list[tuple[int, datetime]]] = {}
    candidates = set(village.candidate_ids)
    scheduled = []
    deferred = []
    ordered_ids = list(dict.fromkeys(ranked_ids))
    if village.cwl_windows:
        # Fill slots with upgrades that can start now before reserving builders after CWL.
        def must_wait(upgrade_id: str) -> bool:
            item = catalog.upgrades.get(upgrade_id)
            return bool(item and item.hero and protected_by_cwl(
                village, village.as_of, village.as_of + timedelta(seconds=item.duration_seconds),
            ))

        ordered_ids.sort(key=must_wait)
    for upgrade_id in ordered_ids:
        item = catalog.upgrades.get(upgrade_id)
        if item is None or upgrade_id not in candidates:
            reason = "UNKNOWN_UPGRADE"
        elif levels.get(item.target_id) != item.from_level or any(
            levels.get(target, 0) < level for target, level in item.prerequisites.items()
        ):
            reason = "PREREQUISITE_UNMET"
        elif village.source == "manual" and any(resource not in balances for resource in item.cost):
            reason = "RESOURCE_BALANCE_UNKNOWN"
        elif any(amount > balances.get(resource, 0) for resource, amount in item.cost.items()):
            reason = "INSUFFICIENT_RESOURCES"
        else:
            compatible = [slot.id for slot in village.slots if slot.kind == item.slot_kind]
            slot_id = min(compatible, key=lambda key: (free_at[key], key), default=None)
            reason = "NO_COMPATIBLE_SLOT"
            if slot_id is not None:
                ready_at = _prerequisites_ready_at(item, village, completions)
                start = max(ready_at, free_at[slot_id])
                end = start + timedelta(seconds=item.duration_seconds)
                original_end = end
                if item.hero:
                    for window in village.cwl_windows:
                        if start < window.end and end > window.start:
                            start, end = window.end, window.end + timedelta(seconds=item.duration_seconds)
                limit = village.as_of + planning_horizon(village)
                if end <= limit:
                    scheduled.append(ScheduledUpgrade(
                        upgrade_id=upgrade_id, slot_id=slot_id, start=start, end=end, cost=item.cost,
                    ))
                    for resource, amount in item.cost.items():
                        balances[resource] = balances.get(resource, 0) - amount
                    free_at[slot_id] = end
                    levels[item.target_id] = item.to_level
                    completions.setdefault(item.target_id, []).append((item.to_level, end))
                    continue
                reason = CWL_ISSUE if original_end <= limit and end > original_end else "OUTSIDE_PLANNING_WINDOW"
        deferred.append(DeferredUpgrade(upgrade_id=upgrade_id, reason_code=reason))

    scheduled.sort(key=lambda item: (item.start, item.slot_id, item.upgrade_id))
    return UpgradePlan(scheduled=scheduled, deferred=deferred)


def _prerequisites_ready_at(
    item: UpgradeSpec, village: VillageState, completions: dict[str, list[tuple[int, datetime]]],
) -> datetime:
    requirements = item.prerequisites.copy()
    requirements[item.target_id] = max(requirements.get(item.target_id, 0), item.from_level)
    ready_at = village.as_of
    for target, required in requirements.items():
        if village.target_levels.get(target, 0) < required:
            ready_at = max(ready_at, next(end for level, end in completions[target] if level >= required))
    return ready_at


def _issue(code: str, path: str, subject: str) -> ValidationIssue:
    return ValidationIssue(code=code, severity="error", path=path,
                           message=f"{subject}: {code.replace('_', ' ').lower()}.")


def validate_schedule(proposal: VillageProposal, village: VillageState, catalog: UpgradeCatalog) -> ValidationResult:
    """Replay the proposal against the original snapshot, using start and completion times."""
    slots = {slot.id: slot for slot in village.slots}
    occupied_until = {slot.id: slot.available_at for slot in village.slots}
    target_busy_until: dict[str, datetime] = {}
    balances = village.balances.copy()
    levels = village.target_levels.copy()
    completions: list[tuple[datetime, str, int]] = []
    candidates = set(village.candidate_ids)
    seen = set()
    issues = []
    if proposal.input_version != village.version:
        issues.append(_issue("STALE_SNAPSHOT", "/input_version", "Village snapshot"))

    for index, entry in sorted(enumerate(proposal.plan.scheduled), key=lambda pair: pair[1].start):
        while completions and completions[0][0] <= entry.start:
            _, target, level = heappop(completions)
            levels[target] = level
        item = catalog.upgrades.get(entry.upgrade_id)
        path = f"/scheduled/{index}"
        if entry.upgrade_id in seen:
            issues.append(_issue("DUPLICATE_UPGRADE", path, entry.upgrade_id))
            continue
        seen.add(entry.upgrade_id)
        if item is None or entry.upgrade_id not in candidates:
            issues.append(_issue("UNKNOWN_UPGRADE", path, entry.upgrade_id))
            continue

        codes = []
        slot = slots.get(entry.slot_id)
        if slot is None or slot.kind != item.slot_kind or entry.start < occupied_until[entry.slot_id]:
            codes.append("SLOT_UNAVAILABLE")
        if entry.start < target_busy_until.get(item.target_id, village.as_of):
            codes.append("TARGET_BUSY")
        if levels.get(item.target_id) != item.from_level or any(
            levels.get(target, 0) < level for target, level in item.prerequisites.items()
        ):
            codes.append("PREREQUISITE_UNMET")
        if entry.start < village.as_of or entry.end > village.as_of + planning_horizon(village):
            codes.append("OUTSIDE_PLANNING_WINDOW")
        if entry.cost != item.cost or entry.end - entry.start != timedelta(seconds=item.duration_seconds):
            codes.append("CATALOG_MISMATCH")
        if any(amount > balances.get(resource, 0) for resource, amount in item.cost.items()):
            codes.append("INSUFFICIENT_RESOURCES")
        if item.hero and item.target_id in village.required_hero_ids:
            war = village.war_window
            if village.war_status == "unknown":
                codes.append("UNKNOWN_WAR_WINDOW")
            elif war is not None and entry.start < war.end and entry.end > war.start:
                codes.append(WAR_ISSUE)
        if item.hero and protected_by_cwl(village, entry.start, entry.end):
            codes.append(CWL_ISSUE)
        if codes:
            issues.extend(_issue(code, path, entry.upgrade_id) for code in codes)
            continue

        occupied_until[entry.slot_id] = entry.end
        target_busy_until[item.target_id] = entry.end
        heappush(completions, (entry.end, item.target_id, item.to_level))
        for resource, amount in item.cost.items():
            balances[resource] = balances.get(resource, 0) - amount

    for index, entry in enumerate(proposal.plan.deferred):
        if entry.upgrade_id in seen:
            issues.append(_issue("DUPLICATE_UPGRADE", f"/deferred/{index}", entry.upgrade_id))
        seen.add(entry.upgrade_id)

    return ValidationResult(proposal_id=proposal.id, input_version=village.version, passed=not issues, issues=issues)
