"""Matched ticket prices. All amounts are hypothetical and in yen."""
import em11 as e,em11_public as extra,em06 as m,em07,em10_allocation as alloc
from itertools import groupby
from pathlib import Path
import json,numpy as np,pandas as pd

def december(day,slot):
    if day==19:
        assert slot=='night'
        final=m.result_map(m.fetch('reports/20261219/ResultData.json',m.m.MAIN,'90dcd672b5c71707225917e276e9e21dbfd1e19b'))
        ids=[17243378802,17244968418,17245589077]
    else:
        meta=m.m.e.read('em07_manifest.json')
        final=m.result_map(em07.fetch('reports/20261220/ResultData.json',meta,meta['result']))
        ids=[17336428662,17337139686] if slot=='morning' else [17316179131,17316924852,17317074517]
    z=m.batches()
    batch=m.merge([z[i] for i in ids]);pool={};rows=[];excluded={}
    for rid,(_,_,saved,r) in batch.items():
        o=m.odds(r);v=1/np.array([o[n] for n in sorted(o)])
        pool[rid]=v/v.sum()
    counts=alloc.allocate(pool)
    for rid,(_,_,saved,r) in batch.items():
        q=final[rid]
        reason=m.validate(r,q)
        if reason:excluded[rid]=reason;continue
        assert saved<m.post(q)
        actual={i['number']:i for i in q['horses']}
        for i,s in zip(sorted(actual),pool[rid]):
            h=actual[i]
            rows.append(dict(num=i,share=s,size_adapt=counts[rid],rid=rid,slot='am',nm=h['name'],dt=q['raceDate'],raceNumber=q['raceNumber'],venue=q['venue'],startTime=q['startTime'],pos=h['finishPosition'],pod=int(h['finishPosition'] in (1,2,3)),won=int(h['finishPosition']==1)))
    x=pd.DataFrame(rows).sort_values(['startTime','rid','num'])
    if day==19:
        docs=json.loads(Path('em12_public.json').read_text())
        assert set(docs)==set(x.rid)
        pay={rid:extra.verify(rid,g,docs[rid],{}) for rid,g in x.groupby('rid')}
    else:
        pay,ex=e.payouts(x,'em11_extra');extra.supplement(x,pay,ex,'em11_extra')
    return x,pay,excluded

def ticket(a,k):
    assert 3<=k<=7 and len(a)>=max(4,k) and len(set(a))==len(a)
    pick=e.tickets(a[:k],'budget400')
    fourth=tuple(sorted((a[0],a[3] if k==3 else a[2])))
    assert fourth not in pick[0]
    return dict(wide=(pick[0],[]),trio=([],pick[1]),mix=pick,wide4=(pick[0]+[fourth],[]),extra_wide=([fourth],[]))
def describe(rows):
    t=e.stats(rows)
    t['max_red_run']=max([0]+[len(list(g)) for key,g in groupby(rows,key=lambda r:r[3]<r[2]) if key])
    t['profitable_days']=sum(b>a for a,b in t['daily'].values())
    ordered=sorted(rows,key=lambda r:-r[3])
    t['top3']=[[i[1],i[3]] for i in ordered[:3]]
    t['remove_top']=[sum(z[3] for z in ordered[k:])*100/sum(z[2] for z in ordered[k:]) for k in (1,2,3)]
    return t

def group(x,pay):
    logs={}
    for rid,g in x.groupby('rid',sort=False):
        a=e.order(g);k=int(g.size_adapt.iloc[0])
        picks=ticket(a,k)
        for label,w in picks.items():
            stake,gross=e.settle(w,pay[rid])
            logs.setdefault(label,[]).append((g.dt.iloc[0],rid,stake,gross))
        assert logs['wide'][-1][3]+logs['trio'][-1][3]==logs['mix'][-1][3]
        assert logs['wide'][-1][3]+logs['extra_wide'][-1][3]==logs['wide4'][-1][3]
        assert logs['trio'][-1][3]==0 or logs['wide'][-1][3]>0
    out={k:describe(r) for k,r in logs.items()}
    for a,b in [('wide','mix'),('wide','wide4'),('wide4','mix')]:
        d=e.change(logs[a],logs[b])
        d['new_hit']=sum(y[3]>0 and x0[3]==0 for x0,y in zip(logs[a],logs[b]))
        d['lost_hit']=sum(y[3]==0 and x0[3]>0 for x0,y in zip(logs[a],logs[b]))
        if len(d['daily_net'])<2:d.pop('roi_band')
        out[a+'_to_'+b]=d
    return out
def run():
    x=e.load();am=x[x.slot=='am'];prior=x[x.slot=='prior']
    pay,ex=e.payouts(x)
    extra.supplement(am,pay,ex,'em11')
    out=dict(am=group(am,pay),prior=group(prior,pay),paired_am=group(am[am.rid.isin(prior.rid)],pay))
    for d,s in [(19,'night'),(20,'night'),(20,'morning')]:
        t,p,excluded=december(d,s)
        out[str(d)+s]=dict(group(t,p),excluded=excluded)
    return out
if __name__=='__main__':print(json.dumps(run(),indent=2,allow_nan=False))
