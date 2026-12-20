"""Checks the 400 yen scenario in the main period and separately on December 20."""
import em11 as e
import em06 as m
import em07 as seven
import em10_allocation as alloc
import json,numpy as np,pandas as pd
from pathlib import Path
from itertools import combinations

def december(supplement=None):
    meta=m.m.e.read('em07_manifest.json')
    final=m.result_map(seven.fetch('reports/20261220/ResultData.json',meta,meta['result']))
    z=m.batches()
    out={}
    for name,ids in [('morning',[17336428662,17337139686]),('night',[17316179131,17316924852,17317074517])]:
        batch=m.merge([z[i] for i in ids]);pool={};rows=[]
        for rid,(_,_,saved,r) in batch.items():
            o=m.odds(r);nums=sorted(o)
            v=1/np.array([o[n] for n in nums]);pool[rid]=v/v.sum()
        counts=alloc.allocate(pool)
        for rid,(_,_,saved,r) in batch.items():
            q=final[rid]
            if m.validate(r,q):continue
            assert saved<m.post(q)
            actual={i['number']:i for i in q['horses']}
            for i,s in zip(sorted(actual),pool[rid]):
                h=actual[i]
                rows.append(dict(num=i,share=s,size_adapt=counts[rid],rid=rid,slot='am',nm=h['name'],dt=q['raceDate'],raceNumber=q['raceNumber'],venue=q['venue'],startTime=q['startTime'],pos=h['finishPosition'],pod=int(h['finishPosition'] in (1,2,3)),won=int(h['finishPosition']==1)))
        x=pd.DataFrame(rows).sort_values(['startTime','rid','num'])
        pay,ex=e.payouts(x,'em11_extra')
        if supplement: supplement(x,pay,ex,'em11_extra')
        out[name]=dict(pool=len(pool),valid=x.rid.nunique(),excluded=ex,comparison=stress(x,pay))
    return out

def stress(x,pay):
    logs={'fixed5':[],'adaptive':[]};out={}
    for rid,g in x.groupby('rid',sort=False):
        a=e.order(g)
        for label,k in [('fixed5',5),('adaptive',int(g.size_adapt.iloc[0]))]:
            pick=e.tickets(a[:k],'budget400')
            seq=set(a[:2]+[a[k-1]])
            # Two tied thirds do not constitute a winning wide pair.
            order=dict(zip(g.num,g.pos))
            first=[n for n in seq if order[n] in (1,2,3)]
            hit_count=min(len(first),3)
            if len(first)==2 and all(order[n]==3 for n in first):hit_count=1
            if len(first)==3 and sum(order[n]==3 for n in first)>1:hit_count=2
            assert len(seq)==3
            if rid not in pay:
                out.setdefault('no_price',{}).setdefault(label,[]).append(hit_count)
                continue
            # Recalculate by intersecting the three selected horses and actual winning pairs.
            w=sum(v for key,v in pay[rid][0].items() if set(key)<=seq)
            t=sum(v for key,v in pay[rid][1].items() if set(key)==seq)
            assert (w>0)==(hit_count>=2) and (t>0)==(hit_count==3)
            assert e.settle(pick,pay[rid])==(400,w+t)
            logs[label].append((g.dt.iloc[0],rid,400,w+t,w,t))
    if 'no_price' in out:
        out['no_price']={k:dict(n=len(h),at_least_one_hit=sum(i>=2 for i in h),trio=sum(i==3 for i in h)) for k,h in out['no_price'].items()}
    for label,rows in logs.items():
        s=e.stats([r[:4] for r in rows])
        for desc,k in [('wide_only',4),('trio_only',5)]:
            s[desc]=e.stats([(r[0],r[1],300 if k==4 else 100,r[k]) for r in rows])
        s['trio_added_black']=sum(r[4]<=300 and r[3]>400 for r in rows)
        s['trio_lost_black']=sum(r[4]>300 and r[3]<=400 for r in rows)
        ranked=sorted(rows,key=lambda v:-v[3])
        s['largest']=[[r[0],r[1],r[3]] for r in ranked[:3]]
        s['remove_top_n']=[100*sum(r[3] for r in ranked[k:])/(400*(len(rows)-k)) for k in (1,2,3)]
        daily=np.array(list(s['daily'].values()))
        if len(daily)>1:
            ix=np.random.default_rng(20261220).integers(len(daily),size=(10000,len(daily)))
            z=daily[ix].sum(1)
            s['roi_day_band']=np.quantile(100*z[:,1]/z[:,0],[.025,.975]).tolist()
            loo=daily.sum(0)-daily
            s['loo_roi']=[float(f(100*loo[:,1]/loo[:,0])) for f in [min,max]]
            s['profitable_days']=int(sum(daily[:,1]>daily[:,0]))
        out[label]=s
    return out
def incomplete(x,pay):
    meta=json.loads(Path('em11_manifest.json').read_text())
    path=Path('em11_cache.json')
    a=json.loads(path.read_text()) if path.exists() else e.extract(meta)
    out={}
    for label in ['fixed5','adaptive']:
        known=0;unknown_pairs=0;unknown_triples=0;full=0;hits=0
        for rid,g in x.groupby('rid'):
            k=5 if label=='fixed5' else int(g.size_adapt.iloc[0])
            picks=e.tickets(e.order(g)[:k],'budget400')
            top=tuple(sorted(g.num[g.pod==1]))
            if rid in pay:
                known+=e.settle(picks,pay[rid])[1]
                full+=1
                continue
            paid_pairs=[key for key in picks[0] if set(key)<=set(top)]
            hits+=int(bool(paid_pairs))
            if rid in a['wide']:
                day,venue,race,rows=a['wide'][rid]
                assert (day,venue,race)==(g.dt.iloc[0],g.venue.iloc[0],g.raceNumber.iloc[0])
                wp={};names=dict(zip(g.num,g.nm))
                for i,na,j,nb,hit,amount in rows:
                    assert names[i]==na and names[j]==nb and hit and amount>=100
                    wp[tuple(sorted([i,j]))]=amount
                assert set(wp)==set(combinations(top,2))
                known+=sum(wp[key] for key in paid_pairs)
            else:
                unknown_pairs+=len(paid_pairs)
            assert rid not in a['trio']
            unknown_triples+=int(top in picks[1])
        out[label]=dict(n=x.rid.nunique(),verified=full,extra_hits=hits,confirmed_gross=known,
           missing_winning_pairs=unknown_pairs,missing_winning_triples=unknown_triples,
           break_even_gap=400*x.rid.nunique()-known)
    return out
def run():
    data=e.load();pay,_=e.payouts(data)
    out=december()
    out['partial']=incomplete(data[data.slot=='am'],pay)
    out['primary']=stress(data[data.slot=='am'],pay)
    out['evening']=stress(data[data.slot=='prior'],pay)
    return out
if __name__=='__main__':print(json.dumps(run(),indent=2,allow_nan=False))
