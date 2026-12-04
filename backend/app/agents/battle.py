import logging
from collections.abc import Callable
from datetime import datetime, timezone
from time import perf_counter
from uuid import uuid4

from ..contracts.game import BuildingObservation, PlayerProfile, Point
from ..contracts.runs import AttackPlan, BattleProposal, BattleResult, Callout, EventDetails, RunError, ValidationResult
from ..db import SqliteStore
from ..game.attack import is_visible, validate_attack
from .battle_fixture import BattleFixture, revise_fixture_plan
from .gemini import GeminiScoutError

logger = logging.getLogger(__name__)
MAX_PROPOSALS = 3


def run_battle(
    store: SqliteStore, run_id: str, fixture: BattleFixture,
    scout: Callable[[], list[BuildingObservation]] | None = None,
) -> None:
    store.start_run(run_id)
    try:
        pinned = store.get_run(run_id).input
        profile = store.get_profile(pinned.id, pinned.version)
        started = perf_counter()
        observations = fixture.observations if scout is None else scout()
        store.append_event(run_id, EventDetails(
            stage="scout", kind="observations_recorded", duration_ms=(perf_counter() - started) * 1000,
            data={"source": "fixture" if scout is None else "model",
                  "observations": [item.model_dump(mode="json") for item in observations]},
        ))
        if profile.source != "fixture":
            store.finish_run(run_id, "needs_input", error=RunError(
                code="CATALOG_REQUIRED", message="A verified troop catalog is required for this profile.",
            ))
            return

        plan = fixture.initial_plan if scout is None else _plan_from_observations(fixture.initial_plan, observations)
        if plan is None:
            store.finish_run(run_id, "needs_input", error=RunError(
                code="INSUFFICIENT_OBSERVATIONS", message="Upload a clearer screenshot with visible buildings.",
            ))
            return
        _plan_battle(store, run_id, fixture, profile, observations, plan)
    except GeminiScoutError as exc:
        store.finish_run(run_id, "failed", error=RunError(code=exc.code, message=str(exc)))
    except Exception:
        logger.exception("Battle run %s failed", run_id)
        store.finish_run(
            run_id, "failed",
            error=RunError(code="BATTLE_RUN_FAILED", message="The battle workflow failed."),
        )


def _plan_from_observations(plan: AttackPlan, observations: list[BuildingObservation]) -> AttackPlan | None:
    for sighting in observations:
        if not is_visible(sighting) or sighting.position is None:
            continue
        entry = Point(x=0.18 if sighting.position.x >= 0.5 else 0.82, y=0.85)
        callouts = [
            Callout(kind="threat", text="Visible structure candidate", evidence_ids=[sighting.id],
                    position=sighting.position),
            Callout(kind="deploy", text="Illustrative entry for the demo army", evidence_ids=[], position=entry),
        ]
        return plan.model_copy(update={"entry": entry, "callouts": callouts})
    return None


def _plan_battle(
    store: SqliteStore, run_id: str, fixture: BattleFixture, profile: PlayerProfile,
    observations: list[BuildingObservation], plan: AttackPlan,
) -> None:
    for attempt in range(1, MAX_PROPOSALS + 1):
        proposal = BattleProposal(
            id=uuid4().hex, run_id=run_id, kind="battle", attempt=attempt,
            input_version=profile.version, created_at=datetime.now(timezone.utc), plan=plan,
        )
        store.append_event(run_id, EventDetails(
            stage="tactician", kind="proposal_created", attempt=attempt,
            data={"proposal_id": proposal.id, "source": "fixture", "plan": plan.model_dump(mode="json")},
        ))

        started = perf_counter()
        validation = validate_attack(proposal, profile, observations, fixture.catalog)
        store.append_event(run_id, EventDetails(
            stage="critic", kind="validation_completed", attempt=attempt,
            duration_ms=(perf_counter() - started) * 1000, data=validation.model_dump(mode="json"),
        ))
        if validation.passed:
            _publish_reviewed_plan(store, proposal, validation, observations)
            return
        if attempt == MAX_PROPOSALS:
            break
        revised = revise_fixture_plan(plan, validation, profile, fixture.catalog)
        if revised is None:
            break
        store.append_event(run_id, EventDetails(
            stage="critic", kind="revision_requested", attempt=attempt,
            data={"proposal_id": proposal.id, "issue_codes": [issue.code for issue in validation.issues]},
        ))
        plan = revised

    store.finish_run(
        run_id, "rejected",
        error=RunError(code="NO_VALID_ATTACK_PLAN", message="No proposal satisfied the battle constraints."),
    )


def _publish_reviewed_plan(
    store: SqliteStore, proposal: BattleProposal, validation: ValidationResult, observations: list[BuildingObservation],
) -> None:
    approved = (
        validation.passed
        and validation.proposal_id == proposal.id
        and validation.input_version == proposal.input_version
    )
    store.append_event(proposal.run_id, EventDetails(
        stage="reviewer", kind="tool_completed", attempt=proposal.attempt,
        data={"tool": "verify_battle_approval", "proposal_id": proposal.id, "passed": approved},
    ))
    if not approved:
        raise ValueError("Validation must match the reviewed proposal and snapshot")
    store.finish_run(
        proposal.run_id, "approved", validation=validation,
        result=BattleResult(
            kind="battle", proposal_id=proposal.id, observations=observations, plan=proposal.plan,
        ),
    )
