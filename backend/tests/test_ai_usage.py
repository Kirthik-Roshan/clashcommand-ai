from types import SimpleNamespace
from unittest import TestCase

from backend.app.ai_resources import Budget, ResourceManager
from backend.app.ai_usage import UsageLedger


class AccountingTest(TestCase):
    def test_cumulative_and_reconciliation(self):
        ledger = UsageLedger()
        receipt = SimpleNamespace(prompt_token_count=70, response_token_count=30, total_token_count=100)
        self.assertEqual(ledger.receipt(receipt, cumulative=True)["total"], 100)
        self.assertEqual(ledger.receipt(receipt, cumulative=True)["total"], 0)
        receipt.total_token_count = 120
        receipt.response_token_count = 50
        self.assertEqual(ledger.receipt(receipt, cumulative=True)["total"], 20)
        self.assertEqual(ledger.actual["total"], 120)
        self.assertIsNone(ledger.snapshot({})["cost"])
        manager = ResourceManager()
        budget = Budget(100)
        entry = manager.live_tokens("live", 80, budget)
        manager.reconcile([entry], 32, budget)
        self.assertEqual(budget.used, 32)
        manager.live_tokens("live", 68, budget)
