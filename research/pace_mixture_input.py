"""Research-only input contract; upstream provenance must be independently audited."""
from datetime import datetime
import math
from pace_mixture_experiment import mixture

def predict(rows, scenario_probabilities, post_time, roster):
    post = datetime.fromisoformat(post_time)
    if post.utcoffset() is None:
        raise ValueError("timezone required")
    ids = [r["horseKey"] for r in rows]
    if len(ids)!=len(set(ids)) or set(ids)!=set(roster) or len(roster)!=len(ids):
        raise ValueError("roster mismatch")
    rows = sorted(rows,key=lambda r:r["horseKey"])
    for r in rows:
        stamp = datetime.fromisoformat(r["featureAsOf"])
        if stamp.utcoffset() is None or stamp>=post:
            raise ValueError("invalid feature timestamp")
        if r["oddsKind"]!="prepost":
            raise ValueError("closing odds not accepted")
        odds_time = datetime.fromisoformat(r["oddsSourceTime"])
        if odds_time.utcoffset() is None or not 0<(post-odds_time).total_seconds()<=1800:
            raise ValueError("odds freshness")
    scenarios=[]
    for name in ("fast","middle","slow"):
        scores=[float(r["scenarioLogWeights"][name]) for r in rows]
        if any(not math.isfinite(x) for x in scores) or max(scores)-min(scores)>100:
            raise ValueError("invalid log weights")
        scenarios.append([math.exp(x-max(scores)) for x in scores])
    dist=mixture(scenarios,[scenario_probabilities[k] for k in ("fast","middle","slow")])
    return {tuple(rows[i]["horseKey"] for i in t):p for t,p in dist.items()}
