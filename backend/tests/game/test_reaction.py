from datetime import datetime, timezone
from unittest import TestCase

from backend.app.contracts.game import AbilityPolicy, BattleActor, BattleEvent, BattleState
from backend.app.game.reaction import evaluate_ability


class ReactionTests(TestCase):
    def test_only_a_current_confident_simulation_observation_can_apply_ability(self):
        state = BattleState(id="battle", version=2, tick=1, remaining_seconds=25, inventory={},
                            actors={"hero": BattleActor(hp=60, ability_available=True)})
        event = BattleEvent(id="event", battle_id="battle", state_version=2, at=datetime.now(timezone.utc),
                            kind="hero_hp_low", source="simulation", actor_id="hero", value=60, confidence=1.0)
        policy = AbilityPolicy(actor_id="hero", hp_threshold=65)
        self.assertEqual(evaluate_ability(state, event, policy).outcome, "applied")
        for updates, outcome in (
            ({"source": "replay"}, "wrong_trigger"),
            ({"state_version": 1}, "stale_observation"),
            ({"confidence": .9}, "uncertain_observation"),
            ({"value": 59}, "condition_unmet"),
        ):
            with self.subTest(outcome=outcome):
                decision = evaluate_ability(state, event.model_copy(update=updates), policy)
                self.assertEqual(decision.outcome, outcome)
                self.assertIsNone(decision.action)
