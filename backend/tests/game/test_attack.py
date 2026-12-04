import json
import unittest
from pathlib import Path

from backend.app.agents.battle_fixture import load_battle_fixture
from backend.app.contracts.game import PlayerProfile
from backend.app.contracts.runs import BattleProposal
from backend.app.game.attack import validate_attack

SNAPSHOTS = Path(__file__).resolve().parents[3] / "contracts" / "examples" / "snapshots.json"


class AttackValidationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = load_battle_fixture()
        self.profile = PlayerProfile.model_validate(json.loads(SNAPSHOTS.read_text(encoding="utf-8"))[0])
        self.proposal = BattleProposal(
            kind="battle", id="attack", run_id="test", attempt=1, input_version=self.profile.version,
            created_at=self.profile.as_of, plan=self.fixture.initial_plan,
        )

    def test_capacity_boundary(self):
        result = validate_attack(self.proposal, self.profile, self.fixture.observations, self.fixture.catalog)
        self.assertEqual([issue.code for issue in result.issues], ["ARMY_CAPACITY_EXCEEDED"])
        self.proposal.plan.army["demo-troop"] = 10
        self.assertTrue(validate_attack(self.proposal, self.profile, self.fixture.observations, self.fixture.catalog).passed)

    def test_unknown_cost_unavailable_hero_and_uncertain_evidence(self):
        self.proposal.plan.army = {"unknown-troop": 1}
        self.proposal.plan.spells = {"demo-spell": 3}
        self.proposal.plan.hero_ids = ["unavailable-hero"]
        observations = [self.fixture.observations[0].model_copy(update={"confidence": 0.2})]
        result = validate_attack(self.proposal, self.profile, observations, self.fixture.catalog)
        self.assertEqual({issue.code for issue in result.issues}, {
            "TROOP_UNAVAILABLE", "UNKNOWN_SLOT_COST", "SPELL_CAPACITY_EXCEEDED",
            "INVALID_HERO_SELECTION", "UNSUPPORTED_CALLOUT",
        })
