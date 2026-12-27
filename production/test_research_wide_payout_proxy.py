import unittest
from itertools import combinations
from types import SimpleNamespace

import numpy as np
import pandas as pd

from research_longshot_wide_coherent import combinations_for_field, probability_of_any
from research_wide_payout_proxy import cards, fit, marginal, predict


class TestProxy(unittest.TestCase):
    def setUp(self):
        self.rows = pd.DataFrame(dict(raceID=["a", "a", "b", "c"], a=[1,1,1,1], b=[2,3,2,2],
                                      date=["2026-11-21"]*2+["2026-11-22","2026-11-23"],
                                      hit=[1,0,1,1], market=[.1,.01,.2,.3], payout=[800,0,400,900]))

    def test_cutoff_and_clip(self):
        model = fit(self.rows, ["c"])
        self.rows.loc[3, "payout"] = 99999
        self.assertEqual(model, fit(self.rows, ["c"]))
        self.assertEqual(model["winners"], 2)
        np.testing.assert_allclose(predict(model, np.array([.001, .1, .2, .4])), [800,800,400,400])

    def test_invalid_training(self):
        with self.assertRaises(ValueError):
            fit(self.rows, ["b"])
        for value in (np.nan, 0, -5, np.inf):
            self.rows.loc[0, "payout"] = value
            with self.assertRaises(ValueError):
                fit(self.rows, ["c"])

    def test_optimizer_matches_brute_force(self):
        rng = np.random.default_rng(20261212)
        for n in (4, 5, 6, 7):
            pairs, triples, edges = combinations_for_field(n)
            pool = np.arange(len(pairs)-1)
            field = SimpleNamespace(edges=edges, candidate_edges=pool, pair_count=len(pairs))
            for _ in range(4):
                prob = rng.dirichlet(np.ones(len(triples)))
                expected = rng.uniform(40, 130, len(pairs))
                for k in (2, 3):
                    choices = cards(field, n, prob, expected, k)
                    def measure(picks):
                        return probability_of_any(edges, prob, picks), expected[list(picks)].sum()
                    floor, cost = measure(choices["rank"])
                    options = [measure(v) for v in combinations(pool, k)]
                    for name, lower in [("guard", cost), ("maxHit", 0)]:
                        best = max(h for h, r in options if r >= lower-1e-9)
                        actual, reward = measure(choices[name])
                        self.assertAlmostEqual(actual, best)
                        self.assertGreaterEqual(actual+1e-12, floor)
                        self.assertGreaterEqual(reward+1e-9, lower)
                        self.assertTrue(set(choices[name]) <= set(pool))

    def test_third_counts_double_payout_once_and_threshold_inclusive(self):
        r = marginal(pd.Series([0,500,0]), pd.Series([300,900,600]), pd.Series([100,120,99]))
        self.assertEqual(r["extraHits"], 2)
        self.assertEqual(r["thirdYen"], 1300)
        self.assertEqual(r["exploratory"]["paid"], 1200)
        self.assertEqual(r["exploratory"]["stake"], 800)
        self.assertEqual(r["exploratory"]["hits"], 2)


if __name__ == "__main__":
    unittest.main()
