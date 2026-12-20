"""EM-10. Fixed shortlist replay. Run from the research directory with EM-02 inputs."""
import em09 as e
import numpy as np
import pandas as pd
from pathlib import Path
from scipy.stats import binomtest
import json,sys,hashlib

def top5(p,k=5):
    cutoff=np.sort(p)[-min(len(p),k)]
    return (p>cutoff).astype(float)+(p==cutoff)*(min(k,len(p))-sum(p>cutoff))/sum(p==cutoff)

def decide(market,horse,category,number):
    # Inputs are early prices converted to support, frozen horse rank and group, horse number.
    n=len(market)
    assert len(set(number))==n and min(market)>0
    base=top5(market);six=top5(market,6)
    result=dict(base=base,test=base.copy(),six=six,six_test=six.copy(),added=None,removed=None,reason='no_candidate',eligible=0)
    if n<=5:return result
    fifth=np.sort(market)[-5]
    possible=[i for i in range(n) if market[i]<fifth and category[i]=='horse']
    result['eligible']=len(possible)
    if not possible:return result
    if sum(market==fifth)>1:
        result['reason']='fifth_tie';return result
    add=min(possible,key=lambda i:(horse[i],-market[i],number[i]))
    drop=int(np.flatnonzero(market==fifth)[0])
    result['test'][drop]=0;result['test'][add]=1
    result['six_test']=base.copy();result['six_test'][add]=1
    result.update(added=add,removed=drop,reason='swap')
    return result

def evaluate(g,later):
    g=g.sort_values('num')
    market=g.share.to_numpy()
    first=decide(market,g.hr.to_numpy(),g.category.to_numpy(),g.num.to_numpy())
    y=g.won.to_numpy();pod=g.pod.to_numpy();final=top5(1/g.odds.to_numpy())
    assert y.sum()==1
    rec=dict(day=str(g.dt.iloc[0].date()),rid=g.rid.iloc[0],reason=first['reason'],eligible=first['eligible'])
    for z in ['base','test','six','six_test']:
        w=first[z]
        assert abs(w.sum()-min(len(g),6 if z.startswith('six') else 5))<1e-9
        rec[z+'_win']=float(w@y);rec[z+'_pod']=float(w@pod);rec[z+'_final']=float(w@final)
    rec['six_changed']=int(not np.allclose(first['six'],first['six_test']))
    if first['added'] is not None:
        for which in ['added','removed']:
            i=first[which];rec[which+'_final5']=float(final[i]);rec[which+'_win']=int(y[i]);rec[which+'_pod']=int(pod[i])
            if later is not None:
                q=later.loc[g.num].to_numpy()
                rec[which+'_morning5']=float(top5(q)[i])
    return rec

def summarize(records):
    assert len({r['rid'] for r in records})==len(records)
    x=pd.DataFrame(records)
    out=dict(n=len(x),eligible=int(sum(x.eligible)),counts=x.reason.value_counts().to_dict(),
             six_changed=int(x.six_changed.sum()),multi=int(sum(x.eligible>1)))
    for c in ['base','test','six','six_test']:
        out[c]={key:float(x[c+'_'+key].sum()) for key in ['win','pod','final']}
    for label,col1,col2 in [('five','base','test'),('six_diff','six','six_test')]:
        d=x[col2+'_win']-x[col1+'_win']
        result=dict(gained=float(d[d>0].sum()),lost=float(-d[d<0].sum()),
            difference=float(d.mean()),daily={k:float(g.sum()) for k,g in d.groupby(x.day)},
            day_bootstrap=e.em08.bootstrap(d.to_numpy(),x.day.to_numpy()))
        result['day_bootstrap']['days_improved']=int(sum(v>0 for v in result['daily'].values()))
        if np.isin(d,[-1.,0.,1.]).all() and sum(d!=0)>0:
            result['exact_p']=binomtest(int(sum(d>0)),int(sum(d!=0))).pvalue
        out[label]=result
    out['swap_sums']={k:float(x[k].sum()) for k in x if k.startswith(('added_','removed_'))}
    return out

def prepare(raw):
    frames=e.em08.early_frames(raw)
    return {key:e.classify(z) for key,z in frames.items()}
def replay(frames):
    morning={rid:v.set_index('num').share for rid,v in frames['matched_am'].groupby('rid')}
    out={}
    for label,g in frames.items():
        data=[evaluate(v,morning[rid] if label=='evening' else None) for rid,v in g.groupby('rid')]
        out[label]=summarize(data)
    return out
def run():
    d,meta=e.features()
    old=json.loads(Path('em09_result.json').read_bytes())['horse_model']
    assert old['columns']==meta['columns'] and old['active']==meta['active']
    for k in ['weights','mean','sd']:np.testing.assert_allclose(old[k],meta[k],atol=1e-8,rtol=0)
    return replay(prepare(d))
if __name__=='__main__':print(json.dumps(run(),indent=2,allow_nan=False))
