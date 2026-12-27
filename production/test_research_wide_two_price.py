import unittest
from itertools import combinations

import numpy as np

from research_longshot_wide_coherent import (
    Race, combinations_for_field, outcome_probabilities, pair_marginals, probability_of_any,
)
from research_wide_two_price import MIN_CHANCE, propose, summarize


class TwoPriceTests(unittest.TestCase):
    def test_search_against_enumeration(self):
        rng = np.random.default_rng(20261212)
        states = set()
        for n in (6, 8, 10):
            pairs, triples, edges = combinations_for_field(n)
            pairs = pairs + 1
            candidates = np.arange(len(pairs))[1:]
            model = dict(spec="test", mean=[0, 0], scale=[1, 1], coefficients=[0, 1])
            for scale in (0.25, 0.9, 1.4):
                for _ in range(6):
                    x = np.column_stack((rng.normal(size=len(triples)), rng.normal(size=len(triples))))
                    field = Race(None, x, edges, None, None, candidates, len(pairs))
                    p = outcome_probabilities(field, model)
                    q = pair_marginals(field, p)
                    low = np.maximum(1, rng.uniform(0.45, 1.55, len(q))*scale/q)
                    quotes = {tuple(v): (price, price+1) for v, price in zip(pairs, low, strict=True)}
                    test = propose(field, pairs, quotes, model)
                    if not test["entry"]:
                        continue
                    plans = test["plans"]
                    if plans["skip"]:
                        self.assertEqual(plans["rank"], plans["replace"])
                        states.add("keep")
                        continue
                    expected = []
                    for a, b in combinations(candidates, 2):
                        chance = probability_of_any(edges, p, [a, b])
                        total = q[a]*low[a] + q[b]*low[b]
                        if min(low[a], low[b]) >= 2 and total >= 2 and chance >= MIN_CHANCE:
                            expected.append((chance, total, -a, -b))
                    if not expected:
                        self.assertIsNone(plans["replace"])
                        states.add("skip")
                    else:
                        chance, _, a, b = max(expected)
                        self.assertEqual(pairs[[-a, -b]].tolist(), plans["replace"]["pairs"])
                        self.assertAlmostEqual(100*chance, plans["replace"]["predictedHitPct"])
                        states.add("change")
        self.assertEqual(states, {"keep", "skip", "change"})

    def test_pending_is_not_a_realized_loss(self):
        plan = dict(predictedHitPct=23, predictedLowerPct=101, predictedUpperPct=120)
        sample = dict(entry=True, plans=dict(rank=plan, skip=plan, replace=plan),
                      resultState="awaitingPayout", quoteAgeSeconds=50)
        report = summarize([sample])
        self.assertEqual(report["policies"]["rank"]["pending"], 1)
        self.assertIsNone(report["policies"]["rank"]["roiPct"])
        self.assertIsNone(report["policies"]["rank"]["hitCount"])
        self.assertNotIn("substitutionDeltaYen", report["attribution"])


if __name__ == "__main__":
    unittest.main()
