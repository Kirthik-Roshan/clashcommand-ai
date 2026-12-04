from unittest import TestCase

from backend.app.ai_resources import Budget, ResourceDenied, ResourceManager


class ResourcesTest(TestCase):
    def test_separate_lanes_and_rolling_and_daily_limits(self):
        now = [0]
        manager = ResourceManager({"rest": {"m": {"rpm": 1, "daily": 2, "tpm": 100}}}, clock=lambda: now[0])
        with manager.admit("rest", "m", 40), manager.admit("live", "m"):
            for _ in range(5):
                manager.live_tokens("m", 100, Budget())
        with self.assertRaisesRegex(ResourceDenied, "request rate"):
            with manager.admit("rest", "m"):
                pass
        now[0] += 60
        with self.assertRaisesRegex(ResourceDenied, "token rate"):
            with manager.admit("rest", "m", 110):
                pass
        with manager.admit("rest", "m", 40):
            pass
        now[0] += 60
        with self.assertRaisesRegex(ResourceDenied, "Daily"):
            with manager.admit("rest", "m"):
                pass

    def test_priority_budget_and_breaker(self):
        manager = ResourceManager()
        with manager.admit("rest", "m"):
            with self.assertRaises(ResourceDenied), manager.admit("rest", "m"):
                pass
            with manager.admit("rest", "m", critical=True):
                pass
        budget = Budget(7)
        manager.live_tokens("m", 5, budget)
        with self.assertRaisesRegex(ResourceDenied, "budget"):
            manager.live_tokens("m", 3, budget)
        self.assertEqual(budget.used, 5)
        for _ in range(3):
            manager.provider_failure("live", "m")
        with self.assertRaisesRegex(ResourceDenied, "cooling"):
            with manager.admit("live", "m"):
                pass
