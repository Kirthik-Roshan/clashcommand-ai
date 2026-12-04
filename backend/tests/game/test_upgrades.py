import json
import unittest
from datetime import timedelta
from pathlib import Path

from backend.app.contracts.game import VillageState
from backend.app.contracts.runs import VillageProposal
from backend.app.game.catalog import load_fixture_upgrade_catalog
from backend.app.game.upgrades import schedule_upgrades, validate_schedule

SNAPSHOTS = Path(__file__).resolve().parents[3] / "contracts" / "examples" / "snapshots.json"


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.village = VillageState.model_validate(json.loads(SNAPSHOTS.read_text(encoding="utf-8"))[1])
        self.catalog = load_fixture_upgrade_catalog()

    def test_cross_slot_prerequisite_requires_completed_upgrade(self):
        research = self.catalog.upgrades["demo-troop-02"]
        research.prerequisites = {"demo-building": 2}
        plan = schedule_upgrades(self.village, ["demo-building-02", "demo-troop-02"], self.catalog)
        building, troop = plan.scheduled
        self.assertEqual(troop.start, building.end)
        proposal = VillageProposal(
            kind="village", id="candidate", run_id="test", attempt=1, input_version=1,
            created_at=self.village.as_of, plan=plan,
        )
        self.assertTrue(validate_schedule(proposal, self.village, self.catalog).passed)
        troop.start -= timedelta(seconds=1)
        troop.end -= timedelta(seconds=1)
        result = validate_schedule(proposal, self.village, self.catalog)
        self.assertEqual([issue.code for issue in result.issues], ["PREREQUISITE_UNMET"])

    def test_scheduler_and_validator_support_consecutive_target_levels(self):
        original = self.catalog.upgrades["demo-building-02"]
        self.catalog.upgrades["demo-building-03"] = original.model_copy(update={"from_level": 2, "to_level": 3})
        self.village.candidate_ids.append("demo-building-03")
        self.village.balances["gold"] = 200
        plan = schedule_upgrades(self.village, ["demo-building-02", "demo-building-03"], self.catalog)
        first, second = plan.scheduled
        self.assertEqual(second.start, first.end)
        proposal = VillageProposal(
            kind="village", id="candidate", run_id="test", attempt=1, input_version=1,
            created_at=self.village.as_of, plan=plan,
        )
        self.assertTrue(validate_schedule(proposal, self.village, self.catalog).passed)
        self.village.balances["gold"] = 199
        result = validate_schedule(proposal, self.village, self.catalog)
        self.assertEqual([issue.code for issue in result.issues], ["INSUFFICIENT_RESOURCES"])
