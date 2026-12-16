"""Research-only scenario mixture; no production integration."""
import itertools
import math
import random
import unittest

def triples(weights):
    w = tuple(float(x) for x in weights)
    if len(w)<3 or any(not math.isfinite(x) or x<=0 for x in w):
        raise ValueError("positive finite weights required")
    w = tuple(x/max(w) for x in w)
    total = math.fsum(w)
    out = {}
    for t in itertools.combinations(range(len(w)),3):
        out[t] = math.fsum(w[i]/total * w[j]/math.fsum(w[k] for k in range(len(w)) if k!=i) * w[l]/math.fsum(w[k] for k in range(len(w)) if k not in (i,j)) for i,j,l in itertools.permutations(t))
    return out

def mixture(scenarios, probabilities):
    if len(scenarios)!=len(probabilities) or not scenarios or any(not math.isfinite(p) or p<0 for p in probabilities) or not math.isclose(math.fsum(probabilities),1,abs_tol=1e-12):
        raise ValueError("invalid scenario probabilities")
    if len({len(s) for s in scenarios})!=1:
        raise ValueError("inconsistent roster")
    distributions=[triples(s) for s in scenarios]
    return {t:math.fsum(p*d[t] for p,d in zip(probabilities,distributions)) for t in distributions[0]}

class Tests(unittest.TestCase):
    def test_invariants(self):
        rng=random.Random(20261216)
        for n in range(4,19):
            for _ in range(30):
                s=[[math.exp(rng.uniform(-4,4)) for _ in range(n)] for _ in range(3)]
                d=mixture(s,[.3,.5,.2])
                self.assertAlmostEqual(sum(d.values()),1)
                self.assertTrue(all(p>=0 for p in d.values()))
                marg=[sum(p for t,p in d.items() if i in t) for i in range(n)]
                self.assertAlmostEqual(sum(marg),3)
                self.assertTrue(all(0<=p<=1+1e-12 for p in marg))
                pairs=[sum(p for t,p in d.items() if i in t and j in t) for i,j in itertools.combinations(range(n),2)]
                self.assertAlmostEqual(sum(pairs),3)
    def test_identical(self):
        w=[1,2,3,4]
        for t,p in triples(w).items():
            self.assertAlmostEqual(mixture([w,w],[.3,.7])[t],p)
    def test_invalid(self):
        with self.assertRaises(ValueError):
            mixture([[1,2,3]],[.5])

if __name__=="__main__":
    unittest.main()
