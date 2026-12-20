"""Secondary control and payout overlap; see EM13_CHECK_PLAN.md."""
import em13_trio as trio, em13_rank as ranks, em12, em11 as e,em11_public as extra
import json,numpy as np,pandas as pd
from scipy.special import softmax
from pathlib import Path
from itertools import permutations

def true_prob(v,winners):
    return sum(v[i]*v[j]*v[k]/((1-v[i])*(1-v[i]-v[j])) for i,j,k in permutations(winners))
def check(t,pay,reference):
    losses=[];scores=[];cash=[];same=0
    for rid,g in t.groupby('rid',sort=False):
        g=g.sort_values(['share','num'],ascending=[False,True])
        p=g.share.to_numpy()
        flatten=p**.8;flatten/=flatten.sum()
        horse=softmax(g.horse_score.to_numpy())
        blend=flatten*horse**.2;blend/=blend.sum()
        y=g.pod.to_numpy()
        winners=np.flatnonzero(y)
        date=g.dt.iloc[0]
        row=dict(day=date);brier=dict(day=date)
        for name,v in [('market',p),('flat',flatten),('blend',blend)]:
            row[name]=float(-np.log(true_prob(v,winners)))
            brier[name]=float(np.mean((trio.distribution(v)[1][1:5]-y[1:5])**2))
        losses.append(row);scores.append(brier)
        nums=g.num.to_numpy()
        first=tuple(sorted(nums[np.lexsort((nums,-blend))[:3]]))
        last=tuple(sorted(nums[[0,1,int(g.size_adapt.iloc[0])-1]]))
        same+=int(first==last)
        money=pay[rid][1]
        cash.append([money.get(first,0),money.get(last,0)])
    a,b=np.array(cash).T
    both=(a>0)&(b>0)
    assert np.array_equal(a[both],b[both])
    out=dict(same_pick=same,both=int(both.sum()),common_gross=int(a[both].sum()))
    for k,amount in [('blend',a),('adaptive',b)]:
        v=reference['ticket'][k]
        assert v['gross']==amount.sum() and v['hit']==sum(amount>0)
        h=amount[amount>0]
        out[k]=dict(only=int(len(h)-sum(both)),only_gross=int(amount[~both].sum()),
            median=float(np.median(h)),mean=float(h.mean()),max=int(h.max()))
    for key,obs in [('trio_loss',losses),('second_fifth',scores)]:
        z=trio.stats(obs)
        for k in ['market','blend']:
            assert abs(z[k]['mean']-reference[key][k]['mean'])<1e-10
        z['blend_vs_flat']=trio.stats([dict(day=r['day'],market=r['flat'],blend=r['blend']) for r in obs])['blend']
        out[key]=z
    return out
def run():
    x=em12.load()
    pay,ex=e.payouts(x)
    extra.supplement(x[x.slot=='am'],pay,ex,'em11')
    ref=json.loads(Path('em13_trio.json').read_text())
    return {name:check(g,pay,ref[name]) for name,g in dict(**ranks.samples(x),am=x[x.slot=='am']).items()}
if __name__=='__main__':print(json.dumps(run(),allow_nan=False,indent=1))
