from types import SimpleNamespace
from unittest import TestCase

import numpy as np

from backend.app.live_sampling import FrameSampler, SamplingSettings


def frame(at, level=0):
    return SimpleNamespace(sequence=round(at * 20) + 1, at=at, signature=np.full((36, 64), level, dtype=np.uint8))


class SamplingTests(TestCase):
    def test_duplicate_gap_and_freshness(self):
        sampler = FrameSampler(SamplingSettings())
        first = frame(0)
        self.assertTrue(sampler.ready(first, 0))
        sampler.sent(first, 0)
        self.assertFalse(sampler.ready(frame(4.8), 4.8))
        self.assertTrue(sampler.ready(frame(5), 5))
        self.assertFalse(sampler.ready(frame(1), 5))

    def test_normal_and_high_intervals(self):
        sampler = FrameSampler(SamplingSettings())
        sampler.sent(frame(0), 0)
        self.assertFalse(sampler.ready(frame(1, 6), 1))
        self.assertTrue(sampler.ready(frame(2, 6), 2))
        self.assertTrue(sampler.ready(frame(1, 25), 1))

    def test_same_deterministic_footage(self):
        samplers = [FrameSampler(SamplingSettings(), fixed) for fixed in (True, False)]
        counts = [0, 0]
        active_hits = [set(), set()]
        for tick in range(600):
            at = tick / 20
            busy = 10 <= at < 12 or 21 <= at < 23
            shot = frame(at, round(at * 45) % 135 if busy else 0)
            for index, sampler in enumerate(samplers):
                if sampler.ready(shot, at):
                    sampler.sent(shot, at)
                    counts[index] += 1
                    if busy:
                        active_hits[index].add(1 if at < 12 else 2)
        print(f"Synthetic 600-frame replay: fixed={counts[0]}, adaptive={counts[1]}")
        self.assertEqual(counts[0], 30)
        self.assertLess(counts[1], 15)
        self.assertEqual(active_hits, [{1, 2}, {1, 2}])
