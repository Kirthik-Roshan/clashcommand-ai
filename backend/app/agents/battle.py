import logging
from math import hypot
from collections.abc import Callable
from datetime import datetime, timezone
from time import perf_counter
from uuid import uuid4

from ..contracts.game import AbilityPolicy, BuildingObservation, PlayerProfile, Point
from ..contracts.runs import ArmyCapacity, AttackPlan, BattleInventory, BattleProposal, BattleResult, Callout, EventDetails, RunError, ValidationIssue, ValidationResult
from ..db import SqliteStore
from ..game.army_capacity import resolve_capacity
from ..game.attack import is_visible, validate_attack
from ..game.simulation import load_fixture_simulation
from .battle_fixture import BattleFixture, revise_fixture_plan
from .gemini import GeminiScoutError

logger = logging.getLogger(__name__)
MAX_PROPOSALS = 3
Strategist = Callable[[PlayerProfile, list[BuildingObservation], AttackPlan, ValidationResult | None], AttackPlan | list[AttackPlan]]


def run_battle(
    store: SqliteStore, run_id: str, fixture: BattleFixture,
    scout: Callable[[], list[BuildingObservation]] | None = None,
    strategist: Strategist | None = None,
    inventory: BattleInventory | None = None,
) -> None:
    store.start_run(run_id)
    try:
        pinned = store.get_run(run_id).input
        profile = store.get_profile(pinned.id, pinned.version)
        started = perf_counter()
        try:
            observations = fixture.observations if scout is None else scout()
        except GeminiScoutError as exc:
            if inventory is None or strategist is None or exc.code not in {"INVALID_MODEL_OUTPUT", "MODEL_REQUEST_REJECTED"}:
                raise
            observations = []
        store.append_event(run_id, EventDetails(
            stage="scout", kind="observations_recorded", duration_ms=(perf_counter() - started) * 1000,
            data={"source": "fixture" if scout is None else "model" if observations else "unavailable",
                  "observations": [item.model_dump(mode="json") for item in observations]},
        ))
        if profile.source != "fixture" and inventory is None:
            store.finish_run(run_id, "needs_input", error=RunError(
                code="CATALOG_REQUIRED", message="A verified troop catalog is required for this profile.",
            ))
            return

        plan = fixture.initial_plan if scout is None else _plan_from_observations(fixture.initial_plan, observations)
        if plan is None and inventory is not None and strategist is not None:
            # The advisory strategist still sees the uploaded image. Give it an empty
            # seed and no verified structures rather than borrowing synthetic tactics.
            plan = AttackPlan(army={}, spells={}, hero_ids=[], entry=Point(x=.5, y=.5), callouts=[])
        if plan is None:
            store.finish_run(run_id, "needs_input", error=RunError(
                code="INSUFFICIENT_OBSERVATIONS", message="Upload a clearer screenshot with visible buildings.",
            ))
            return
        if scout is not None and inventory is None:
            # Reserve deliberate overload for the reproducible offline rejection fixture.
            unit = next(iter(fixture.initial_plan.army))
            if unit not in profile.troop_levels:
                store.finish_run(run_id, "needs_input", error=RunError(
                    code="DEMO_TROOP_REQUIRED", message="Enable the synthetic troop to build a validated demo army.",
                ))
                return
            capacity = profile.troop_capacity // (fixture.catalog.troop_slots[unit] or 1)
            if capacity < 1:
                store.finish_run(run_id, "needs_input", error=RunError(
                    code="DEMO_CAPACITY_REQUIRED", message="Set enough capacity for at least one demo troop.",
                ))
                return
            plan = plan.model_copy(update={
                "army": {unit: min(plan.army[unit], capacity)},
                "hero_ids": [hero for hero in profile.available_hero_ids if hero == "demo-hero"],
            })
        _plan_battle(store, run_id, fixture, profile, observations, plan, strategist, inventory)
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
    observations: list[BuildingObservation], plan: AttackPlan, strategist: Strategist | None,
    inventory: BattleInventory | None,
) -> None:
    feedback = None
    for attempt in range(1, MAX_PROPOSALS + 1):
        started = perf_counter()
        candidates: list[AttackPlan] = []
        if strategist is not None:
            try:
                proposed = strategist(profile, observations, plan, feedback)
            except GeminiScoutError as exc:
                if inventory is None or exc.code != "INVALID_MODEL_OUTPUT" or attempt == MAX_PROPOSALS:
                    raise
                feedback = ValidationResult(proposal_id=uuid4().hex, input_version=profile.version, passed=False,
                                            issues=[ValidationIssue(code=exc.code, severity="error", path="/candidates",
                                                                    message="Return complete JSON matching the specified plan format.")])
                store.append_event(run_id, EventDetails(stage="critic", kind="revision_requested", attempt=attempt,
                                                       data={"issue_codes": [exc.code]}))
                continue
            if isinstance(proposed, list):
                plan, *candidates = proposed
            else:
                plan = proposed
        proposal = BattleProposal(
            id=uuid4().hex, run_id=run_id, kind="battle", attempt=attempt,
            input_version=profile.version, created_at=datetime.now(timezone.utc), plan=plan,
        )
        store.append_event(run_id, EventDetails(
            stage="tactician", kind="proposal_created", attempt=attempt,
            duration_ms=(perf_counter() - started) * 1000,
            data={"proposal_id": proposal.id,
                  "source": "model" if strategist else ("fixture" if observations == fixture.observations else "local"),
                  "plan": plan.model_dump(mode="json")},
        ))

        started = perf_counter()
        validation = (
            validate_attack(proposal, profile, observations, fixture.catalog) if inventory is None
            else validate_attack(proposal, profile, observations, fixture.catalog, inventory, require_full_plan=True)
        )
        alternatives: list[AttackPlan] = []
        if validation.passed and inventory is not None:
            alternatives = _review_alternatives(store, proposal, candidates, profile, observations, fixture, inventory)
            if not alternatives:
                validation = validation.model_copy(update={"passed": False, "issues": [ValidationIssue(
                    code="NO_VALID_ALTERNATE_STRATEGY", severity="error", path="/alternatives",
                    message="Supply a complete alternative with a different entry, valid evidence, and the same inventory limits.",
                )]})
        store.append_event(run_id, EventDetails(
            stage="critic", kind="validation_completed", attempt=attempt,
            duration_ms=(perf_counter() - started) * 1000, data=validation.model_dump(mode="json"),
        ))
        if validation.passed:
            capacity = resolve_capacity(inventory, observations) if inventory is not None else None
            _publish_reviewed_plan(store, proposal, validation, observations, profile, fixture, capacity, alternatives)
            return
        if attempt == MAX_PROPOSALS:
            break
        revised = plan if strategist else revise_fixture_plan(plan, validation, profile, fixture.catalog)
        if revised is None:
            break
        store.append_event(run_id, EventDetails(
            stage="critic", kind="revision_requested", attempt=attempt,
            data={"proposal_id": proposal.id, "issue_codes": [issue.code for issue in validation.issues]},
        ))
        plan, feedback = revised, validation

    store.finish_run(
        run_id, "rejected",
        error=RunError(code="NO_VALID_ATTACK_PLAN", message="No proposal satisfied the battle constraints."),
    )


def _review_alternatives(
    store: SqliteStore, proposal: BattleProposal, plans: list[AttackPlan], profile: PlayerProfile,
    observations: list[BuildingObservation], fixture: BattleFixture, inventory: BattleInventory,
) -> list[AttackPlan]:
    approved: list[AttackPlan] = []
    for plan in plans:
        candidate = proposal.model_copy(update={"id": uuid4().hex, "plan": plan})
        check = validate_attack(candidate, profile, observations, fixture.catalog, inventory, require_full_plan=True)
        distinct = all(
            hypot(plan.entry.x - other.entry.x, plan.entry.y - other.entry.y) >= .22
            for other in (proposal.plan, *approved)
        )
        passed = check.passed and distinct
        store.append_event(proposal.run_id, EventDetails(
            stage="critic", kind="tool_completed", attempt=proposal.attempt,
            data={"tool": "validate_alternate_strategy", "proposal_id": candidate.id, "passed": passed,
                  "issue_codes": [item.code for item in check.issues] + ([] if distinct else ["ENTRY_TOO_SIMILAR"])},
        ))
        if passed:
            approved.append(plan)
    return approved


def _publish_reviewed_plan(
    store: SqliteStore, proposal: BattleProposal, validation: ValidationResult, observations: list[BuildingObservation],
    profile: PlayerProfile, fixture: BattleFixture, capacity: ArmyCapacity | None, alternatives: list[AttackPlan],
) -> None:
    started = perf_counter()
    approved = (
        validation.passed
        and validation.proposal_id == proposal.id
        and validation.input_version == proposal.input_version
    )
    store.append_event(proposal.run_id, EventDetails(
        stage="reviewer", kind="tool_completed", attempt=proposal.attempt,
        duration_ms=(perf_counter() - started) * 1000,
        data={"tool": "verify_battle_approval", "proposal_id": proposal.id, "passed": approved},
    ))
    if not approved:
        raise ValueError("Validation must match the reviewed proposal and snapshot")
    alternative = None if capacity is not None else _validate_alternate_entry(store, proposal, observations, profile, fixture)
    contingency = None
    if proposal.plan.hero_ids:
        scenario = load_fixture_simulation()
        if scenario.hero_id in proposal.plan.hero_ids:
            contingency = AbilityPolicy(actor_id=scenario.hero_id, hp_threshold=scenario.ability_threshold)
    store.finish_run(
        proposal.run_id, "approved", validation=validation,
        result=BattleResult(
            kind="battle", proposal_id=proposal.id, observations=observations, plan=proposal.plan,
            alternate_entry=alternative, alternatives=alternatives,
            contingency=contingency, advisory=capacity is not None, army_capacity=capacity,
        ),
    )


def _validate_alternate_entry(
    store: SqliteStore, proposal: BattleProposal, observations: list[BuildingObservation],
    profile: PlayerProfile, fixture: BattleFixture,
) -> Point | None:
    primary = proposal.plan.entry
    point = Point(x=0.18 if primary.x >= 0.5 else 0.82, y=primary.y)
    alternate_plan = proposal.plan.model_copy(update={
        "entry": point, "callouts": [item for item in proposal.plan.callouts if item.kind == "threat"] + [
            Callout(kind="deploy", text="Use the alternate training entry.", evidence_ids=[], position=point),
        ],
    })
    candidate = proposal.model_copy(update={"id": uuid4().hex, "plan": alternate_plan})
    started = perf_counter()
    check = validate_attack(candidate, profile, observations, fixture.catalog)
    store.append_event(proposal.run_id, EventDetails(
        stage="reviewer", kind="tool_completed", attempt=proposal.attempt,
        duration_ms=(perf_counter() - started) * 1000,
        data={"tool": "validate_alternate_entry", "proposal_id": candidate.id, "passed": check.passed},
    ))
    return point if check.passed else None
