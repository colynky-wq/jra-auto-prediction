"""EM-10 supplemental daily allocation. No outcome is passed to the allocator."""
from pathlib import Path
from collections import Counter
import json,subprocess
import em10 as t
import em06_depth as archive
import em05
import numpy as np

def allocate(pool):
    budget=sum(min(len(v),5) for v in pool.values())
    counts={rid:min(3,len(v)) for rid,v in pool.items()}
    slots=[]
    for rid,p in pool.items():
        assert min(p)>0 and abs(sum(p)-1)<1e-8
        for k,x in enumerate(sorted(p,reverse=True)[3:7],4):
            slots.append((-x,rid,k))
    for _,rid,k in sorted(slots)[:budget-sum(counts.values())]:
        assert k==counts[rid]+1
        counts[rid]+=1
    assert sum(counts.values())==budget
    return counts

def score(pool,counts,records):
    rows=[]
    for rid,m in counts.items():
        if rid not in records:continue
        num,result=records[rid]
        by={h['number']:h['finishPosition'] for h in result['horses']}
        y=np.array([int(by[i]==1) for i in num]);pod=np.array([int(by[i] in (1,2,3)) for i in num])
        assert sum(y)==1 and sum(pod)==3
        w=t.top5(pool[rid]);v=t.top5(pool[rid],m)
        rows.append([sum(w),m,w@y,v@y,w@pod,v@pod])
    a=np.array(rows)
    change=a[:,3]-a[:,2]
    return dict(n=len(a),schedule_n=len(pool),baseline_slots=int(round(sum(a[:,0]))),actual_slots=int(sum(a[:,1])),
                distribution={str(i):int(sum(a[:,1]==i)) for i in range(3,8)},before=float(sum(a[:,2])),after=float(sum(a[:,3])),
                gained=float(sum(change[change>0])),lost=float(-sum(change[change<0])),
                pod_before=float(sum(a[:,4])),pod_after=float(sum(a[:,5])))

def summary(days):
    rng=np.random.default_rng(20261220)
    ix=rng.integers(len(days),size=(10000,len(days)))
    n=np.array([v['n'] for v in days.values()])
    delta=np.array([v['after']-v['before'] for v in days.values()])
    band=np.quantile(delta[ix].sum(1)/n[ix].sum(1),[.025,.975]).tolist()
    return dict(daily=days,day_band=band,distribution={str(k):sum(d['distribution'][str(k)] for d in days.values()) for k in range(3,8)},
        totals={k:sum(d[k] for d in days.values()) for k in next(iter(days.values())) if k!='distribution'},
        improved=sum(d['after']>d['before'] for d in days.values()),worse=sum(d['after']<d['before'] for d in days.values()))

def run():
    raw={};archive.history(raw)
    rows={k:{'full':{},'restricted':{}} for k in ['prior','am']}
    for m in em05.e.read('em03_manifest.json'):
        if m['day']=='20261212':continue
        p=Path(m['file']);slot=m['bucket']
        b=p.read_bytes() if p.exists() else subprocess.check_output(['git','show',m['rev']+':'+m['path']])
        assert em05.e.blob(b)==m['blob']
        s=json.loads(b)['snapshots']['previous_evening' if slot=='prior' else 'morning']
        pool={};records={}
        for r in s['races']:
            rid=r['raceID'];o=em05.odds(r);num=sorted(o)
            assert rid not in pool and em05.stamp(m['date'])<em05.post(r)
            v=1/np.array([o[k] for k in num])
            pool[rid]=v/sum(v)
            if slot in raw.get(rid,{}):
                observed,result=raw[rid][slot]
                assert em05.odds(observed)==o
                records[rid]=(num,result)
        rows[slot]['full'][m['day']]=score(pool,allocate(pool),records)
        reduced={k:v for k,v in pool.items() if k in records}
        rows[slot]['restricted'][m['day']]=score(reduced,allocate(reduced),records)
    return {k:{n:summary(days) for n,days in cells.items()} for k,cells in rows.items()}
if __name__=='__main__':print(json.dumps(run(),indent=2,allow_nan=False))
