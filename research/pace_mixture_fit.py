"""Research prototype. Inputs must be audited, frozen pre-post features.
Requires numpy and scipy. No production integration or wagering.
"""
import math
import numpy as np
from scipy.optimize import minimize
from pace_mixture_experiment import mixture

def distribution(r, beta):
    x=np.asarray(r["features"],dtype=float)
    base=np.asarray(r["baseLogWeights"],dtype=float)
    q=np.asarray(r["paceProbabilities"],dtype=float)
    if x.ndim!=3 or x.shape[:2]!=(3,len(base)) or not np.isfinite(x).all() or not np.isfinite(base).all():
        raise ValueError("invalid features")
    scores=base[None,:]+x@beta
    if not np.isfinite(scores).all() or np.any(np.ptp(scores,axis=1)>100):
        raise ValueError("invalid scores")
    return mixture(np.exp(scores-scores.max(axis=1,keepdims=True)).tolist(),q.tolist())

def score(rows,beta):
    losses=[]
    for r in rows:
        d=distribution(r,beta)
        t=tuple(sorted(r["winnerIndices"]))
        if t not in d: raise ValueError("invalid outcome")
        losses.append(-math.log(max(d[t],1e-300)))
    return float(np.mean(losses))

def fit_and_compare(train,test,penalty=0.01):
    if not train or not test or max(r["day"] for r in train)>=min(r["day"] for r in test):
        raise ValueError("strict chronological split required")
    ids=[r["raceID"] for r in train+test]
    if len(set(ids))!=len(ids): raise ValueError("duplicate race")
    if any(r.get("auditPassed") is not True for r in train+test):
        raise ValueError("upstream audit required")
    k=np.asarray(train[0]["features"]).shape[-1]
    zero=np.zeros(k)
    result=minimize(lambda b:score(train,b)+penalty*float(b@b),zero,method="L-BFGS-B",bounds=[(-2,2)]*k)
    if not result.success: raise RuntimeError(str(result.message))
    return {"researchOnly":True,"trainRaces":len(train),"testRaces":len(test),"beta":result.x.tolist(),"baselineNLL":score(test,zero),"mixtureNLL":score(test,result.x),"penalty":penalty}
