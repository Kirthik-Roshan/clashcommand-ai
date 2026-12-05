import logging
from datetime import datetime, timezone
from time import perf_counter
from uuid import uuid4

from ..contracts.game import VillageState
from ..contracts.runs import DeferredUpgrade, EventDetails, RunError, VillageProposal, VillageResult
from ..db import SqliteStore
from ..game.catalog import UpgradeCatalog
from ..game.upgrades import WAR_ISSUE, schedule_upgrades, validate_schedule

logger = logging.getLogger(__name__)
MAX_PROPOSALS = 3


def run_village(store: SqliteStore, run_id: str, catalog: UpgradeCatalog) -> None:
    store.start_run(run_id)
    try:
        pinned = store.get_run(run_id).input
        village = store.get_village(pinned.id, pinned.version)
        if (village.source == "fixture") != (catalog.source == "fixture"):
            store.finish_run(run_id, "needs_input", error=RunError(
                code="CATALOG_REQUIRED", message="A verified upgrade catalog is required for this village.",
            ))
            return
        _propose_schedule(store, run_id, village, catalog)
    except Exception:
        logger.exception("Village run %s failed", run_id)
        store.finish_run(run_id, "failed", error=RunError(
            code="VILLAGE_RUN_FAILED", message="The village planning workflow failed.",
        ))


def _propose_schedule(store: SqliteStore, run_id: str, village: VillageState, catalog: UpgradeCatalog) -> None:
    blocked: dict[str, str] = {}
    for attempt in range(1, MAX_PROPOSALS + 1):
        started = perf_counter()
        ranked = [upgrade_id for upgrade_id in village.candidate_ids if upgrade_id not in blocked]
        plan = schedule_upgrades(village, ranked, catalog)
        plan.deferred.extend(DeferredUpgrade(upgrade_id=key, reason_code=reason) for key, reason in blocked.items())
        store.append_event(run_id, EventDetails(
            stage="economy", kind="tool_completed", attempt=attempt,
            duration_ms=(perf_counter() - started) * 1000, data={"tool": "schedule_upgrades"},
        ))
        proposal = VillageProposal(
            id=uuid4().hex, run_id=run_id, kind="village", attempt=attempt, input_version=village.version,
            created_at=datetime.now(timezone.utc), plan=plan,
        )
        proposal_data = {"proposal_id": proposal.id, "source": village.source}
        if village.source == "fixture":
            proposal_data["plan"] = plan.model_dump(mode="json")
        store.append_event(run_id, EventDetails(
            stage="economy", kind="proposal_created", attempt=attempt,
            data=proposal_data,
        ))

        started = perf_counter()
        validation = validate_schedule(proposal, village, catalog)
        store.append_event(run_id, EventDetails(
            stage="reviewer", kind="validation_completed", attempt=attempt,
            duration_ms=(perf_counter() - started) * 1000, data=validation.model_dump(mode="json"),
        ))
        if validation.passed:
            store.finish_run(run_id, "approved", validation=validation,
                             result=VillageResult(kind="village", proposal_id=proposal.id, plan=plan))
            return
        codes = {issue.code for issue in validation.issues if issue.severity == "error"}
        if "UNKNOWN_WAR_WINDOW" in codes:
            store.finish_run(run_id, "needs_input", error=RunError(
                code="UNKNOWN_WAR_WINDOW", message="Confirm the war window before scheduling required heroes.",
            ))
            return
        if attempt == MAX_PROPOSALS or codes != {WAR_ISSUE}:
            break
        for issue in validation.issues:
            if issue.code == WAR_ISSUE:
                entry = plan.scheduled[int(issue.path.rsplit("/", 1)[1])]
                blocked[entry.upgrade_id] = WAR_ISSUE
        store.append_event(run_id, EventDetails(
            stage="reviewer", kind="revision_requested", attempt=attempt,
            data={"proposal_id": proposal.id, "issue_codes": [WAR_ISSUE], "blocked_upgrade_ids": list(blocked)},
        ))

    store.finish_run(run_id, "rejected", error=RunError(
        code="NO_VALID_UPGRADE_PLAN", message="No schedule satisfied the village constraints.",
    ))
