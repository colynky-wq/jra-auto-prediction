"""Exact fixed-budget return maximization with a baseline joint-hit floor.

Research only. Inputs must come from a verified pre-post source; the pure
optimizer does not certify odds freshness. Values use quoted lower odds.
"""
from itertools import combinations
import numpy as np


def optimize(edges, outcomes, numbers, candidates, lower_odds, *, count=3):
    """Enumerate all eligible cards; maximize expected return under a hit floor."""
    edges=np.asarray(edges,dtype=int)
    outcomes=np.asarray(outcomes,dtype=float)
    numbers=np.asarray(numbers,dtype=int)
    candidates=np.asarray(candidates,dtype=int)
    lower_odds=np.asarray(lower_odds,dtype=float)
    n=len(numbers)
    if count not in (2,3):
        raise ValueError('fixed two or three tickets required')
    if (numbers.ndim!=2 or numbers.shape[1]!=2 or n>153
            or not np.all(numbers[:,0]<numbers[:,1]) or len(set(map(tuple,numbers)))!=n):
        raise ValueError('invalid full-field pair identities')
    if (edges.ndim!=2 or edges.shape[1]!=3 or len(outcomes)!=len(edges)
            or not np.isfinite(outcomes).all() or np.any(outcomes<0)
            or not np.isclose(outcomes.sum(),1,atol=1e-10,rtol=0)
            or np.any(edges<0) or np.any(edges>=n)):
        raise ValueError('invalid top-three distribution')
    if any(len(set(row))!=3 for row in edges):
        raise ValueError('duplicate outcome edge')
    sorted_edges=np.sort(edges,axis=1)
    if len(np.unique(sorted_edges,axis=0))!=len(edges):
        raise ValueError('duplicate top-three outcome')
    # Every outcome must be the three edges of one actual three-horse set.
    if any(len(set(numbers[e].ravel()))!=3 for e in edges):
        raise ValueError('outcome does not describe three horses')
    if (lower_odds.shape!=(n,) or not np.isfinite(lower_odds).all()
            or np.any(lower_odds<1) or candidates.ndim!=1
            or len(np.unique(candidates))!=len(candidates)
            or np.any(candidates<0) or np.any(candidates>=n)):
        raise ValueError('invalid candidate or price coverage')
    marginal=np.bincount(edges.ravel(),weights=np.repeat(outcomes,3),minlength=n)
    # Keep the existing fresh-price eligibility concept and fixed stake.
    eligible=candidates[(lower_odds[candidates]>=count)&
                        (marginal[candidates]*lower_odds[candidates]>=1)]
    eligible=np.sort(eligible)
    if len(eligible)<count:
        return {'state':'skip','reason':'insufficient_eligible_pairs','eligiblePairs':len(eligible)}
    ranked=eligible[np.argsort(-marginal[eligible],kind='stable')]
    baseline=np.sort(ranked[:count])
    reward=marginal*lower_odds

    intersection=np.zeros((n,n))
    for i in range(3):
        for j in range(3):
            np.add.at(intersection,(edges[:,i],edges[:,j]),outcomes)
    cards=np.array(list(combinations(eligible,count)),dtype=int)
    hit=marginal[cards].sum(axis=1)
    for i,j in combinations(range(count),2):
        hit-=intersection[cards[:,i],cards[:,j]]
    if count==3:
        code=lambda x:x[:,0]*n*n+x[:,1]*n+x[:,2]
        codes=code(sorted_edges);order=np.argsort(codes);codes=codes[order]
        keys=code(cards);pos=np.searchsorted(codes,keys)
        bounded=np.minimum(pos,len(codes)-1)
        match=(pos<len(codes))&(codes[bounded]==keys)
        hit[match]+=outcomes[order[bounded[match]]]
    predicted=reward[cards].sum(axis=1)*100
    baseline_row=int(np.flatnonzero(np.all(cards==baseline,axis=1))[0])
    floor=float(hit[baseline_row]);base_return=float(predicted[baseline_row])
    feasible=np.flatnonzero((hit>=floor)&(predicted>=base_return))
    # Lexicographic pair order breaks exact ties; no outcome labels enter selection.
    order=np.lexsort((feasible,-hit[feasible],-predicted[feasible]))
    best=int(feasible[order[0]])

    def describe(index):
        chosen=cards[index]
        mask=np.isin(edges,chosen)
        realized_lower=(mask*lower_odds[edges]*100).sum(axis=1)
        return {'pairs':numbers[chosen].tolist(),'pairIndices':chosen.tolist(),
                'probabilityAnyHit':float(hit[index]),
                'expectedLowerPayoutYen':float(predicted[index]),
                'expectedLowerReturnPct':float(predicted[index]/count),
                'probabilityProfitAtLowerOdds':float(outcomes[realized_lower>count*100].sum()),
                'stakeYen':count*100}
    return {'state':'selected','eligiblePairs':len(eligible),'evaluatedCards':len(cards),
            'baseline':describe(baseline_row),'challenger':describe(best),
            'interpretation':'Predicted constraints under a model; no guarantee of actual hit rate or return.'}
