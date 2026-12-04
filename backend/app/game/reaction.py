from typing import Literal

from ..contracts.game import AbilityPolicy, BattleEvent, BattleState, Contract, Identifier, UseAbilityAction


class AbilityDecision(Contract):
    policy_id: Identifier
    trigger_event_id: Identifier
    outcome: Literal["applied", "wrong_trigger", "stale_observation", "uncertain_observation", "ability_spent", "condition_unmet"]
    action: UseAbilityAction | None = None


def evaluate_ability(state: BattleState, event: BattleEvent, policy: AbilityPolicy) -> AbilityDecision:
    fields = {"policy_id": policy.id, "trigger_event_id": event.id}
    if event.source != policy.source or event.kind != policy.trigger or event.actor_id != policy.actor_id:
        return AbilityDecision(outcome="wrong_trigger", **fields)
    if event.battle_id != state.id or event.state_version != state.version:
        return AbilityDecision(outcome="stale_observation", **fields)
    if event.confidence is None or event.confidence < policy.minimum_confidence:
        return AbilityDecision(outcome="uncertain_observation", **fields)
    hero = state.actors.get(policy.actor_id)
    if hero is None or state.remaining_seconds == 0 or not 0 < hero.hp == event.value <= policy.hp_threshold:
        return AbilityDecision(outcome="condition_unmet", **fields)
    if not hero.ability_available:
        return AbilityDecision(outcome="ability_spent", **fields)
    return AbilityDecision(
        outcome="applied", **fields, action=UseAbilityAction(
            kind="use_ability", actor_id=policy.actor_id, trigger_event_id=event.id, expected_version=state.version,
            policy_id=policy.id, idempotency_key=f"{event.id}:use_ability",
        ),
    )
